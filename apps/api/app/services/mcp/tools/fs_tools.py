"""文件系统工具集（真正处理电脑文件，对应 §16 / §19 / §29 / §31）。

与旧 `file_tools.py` 的区别：这是面向真实电脑文件的完整工具集，
支持列目录、多格式解析、写入、移动重命名、回收站删除、系统打开。

## 安全模型（三层防线）

1. **白名单**：只允许访问 `settings.fs_roots` 内的路径（沙箱 data + 用户工作目录）
2. **黑名单**：系统目录、盘符根目录一律硬拦截，即使被加入白名单也不放行
3. **分级授权**：
   - Level 1 读取类（list/read/info/search）无需确认
   - Level 2 改动类（write/mkdir/move/open）需用户确认
   - Level 3 破坏类（trash 删除）必须明确确认，且**只能进回收站**

删除操作额外约束：单次 ≤ 10 个路径、禁止删除白名单根目录本身、复用回收站可恢复。
"""

from __future__ import annotations

import csv
import io
import json
import os
import subprocess
import sys
from datetime import datetime

from app.config import settings
from app.services.mcp.router import Tool

# --------------------------------------------------------------------------
# 路径安全
# --------------------------------------------------------------------------

# 系统目录黑名单：任何情况下不可访问（Windows / macOS / Linux）
_SYSTEM_DENY = [
    # Windows
    r"C:\Windows",
    r"C:\Program Files",
    r"C:\Program Files (x86)",
    r"C:\ProgramData",
    r"C:\$Recycle.Bin",
    r"C:\System Volume Information",
    r"C:\Recovery",
    r"C:\Boot",
    r"C:\PerfLogs",
    # Unix / macOS
    "/etc",
    "/usr",
    "/bin",
    "/sbin",
    "/lib",
    "/lib64",
    "/boot",
    "/sys",
    "/proc",
    "/dev",
    "/root",
    "/var",
    "/System",
    "/Library",
    "/private",
]

# 文本类扩展名：直接按文本读取
_TEXT_EXT = {
    ".txt", ".md", ".markdown", ".log", ".json", ".xml", ".yaml", ".yml",
    ".ini", ".cfg", ".conf", ".toml", ".env", ".py", ".js", ".ts", ".tsx",
    ".jsx", ".java", ".go", ".rs", ".c", ".h", ".cpp", ".cs", ".php",
    ".rb", ".sh", ".bat", ".ps1", ".sql", ".css", ".scss", ".html", ".htm",
    ".vue", ".lua", ".kt", ".swift", ".r", ".m", ".pl", ".ini",
}
_TABLE_EXT = {".csv", ".tsv"}
_DOC_EXT = {".docx"}
_SHEET_EXT = {".xlsx", ".xlsm"}
_PDF_EXT = {".pdf"}


def _norm(path: str) -> str:
    return os.path.normpath(os.path.abspath(os.path.expanduser(path)))


def _is_within(path: str, root: str) -> bool:
    p, r = os.path.normcase(path), os.path.normcase(root)
    return p == r or p.startswith(r + os.sep)


def _is_drive_root(path: str) -> bool:
    """判断是否磁盘根目录，例如 C:\\ 或 / —— 不允许直接操作根目录。"""
    drive, tail = os.path.splitdrive(path)
    if drive:  # Windows: C:\
        return tail in ("\\", "/", "")
    return path in ("/", "")


def _deny_reason(path: str) -> str | None:
    np = os.path.normcase(path)
    for d in _SYSTEM_DENY:
        nd = os.path.normcase(d)
        if np == nd or np.startswith(nd + os.sep):
            return f"系统目录受保护，禁止访问：{d}"
    if _is_drive_root(path):
        return "禁止直接操作磁盘根目录，请指定子目录"
    return None


# 中文/常用目录别名 -> 白名单目录的 basename 特征
_DIR_ALIASES = {
    "桌面": "desktop",
    "desktop": "desktop",
    "文档": "documents",
    "我的文档": "documents",
    "documents": "documents",
    "下载": "downloads",
    "下载文件夹": "downloads",
    "downloads": "downloads",
    "沙箱": "data",
    "data": "data",
}


def _match_alias_root(alias_key: str) -> str | None:
    """在白名单里找 basename 匹配别名的工作目录（仅在白名单内匹配，不会越权）。"""
    for r in settings.fs_roots:
        name = os.path.basename(r.rstrip("\\/")).lower()
        if alias_key in name:
            return r
    return None


def resolve_path(raw: str, *, default_root: bool = False) -> tuple[str | None, dict | None]:
    """把用户输入解析为白名单内的绝对路径。

    支持：
    - 绝对路径（必须落在白名单内）
    - 相对路径（相对白名单首目录）
    - 中文别名：桌面 / 文档 / 下载 / 沙箱（在白名单内就近匹配）

    返回 (绝对路径, None) 或 (None, 错误字典)。
    """
    roots = settings.fs_roots
    if not roots:
        return None, {"error": "未配置可访问目录（FS_WORKDIRS）"}

    raw = (raw or "").strip().strip('"').strip("'")
    if not raw:
        if default_root:
            return roots[0], None
        return None, {"error": "缺少 path 参数"}

    # —— 别名解析：如「桌面」「文档/报告.docx」 ——
    first_seg, sep, rest = raw.partition("/")
    if not sep:
        first_seg, sep, rest = raw.partition("\\")
    alias_key = _DIR_ALIASES.get(first_seg) or _DIR_ALIASES.get(first_seg.lower())
    if alias_key:
        alias_root = _match_alias_root(alias_key)
        if alias_root:
            target = _norm(os.path.join(alias_root, rest) if rest else alias_root)
            if os.path.exists(target):
                target = os.path.realpath(target)
            if not any(_is_within(target, r) for r in roots):
                return None, {"error": f"路径越权：{raw}", "allowed_roots": roots}
            return target, None
        return None, {"error": f"当前无可访问的「{first_seg}」目录（请检查 FS_WORKDIRS 配置）", "allowed_roots": roots}

    # 相对路径 -> 相对第一个白名单根目录
    candidate = raw if os.path.isabs(raw) else os.path.join(roots[0], raw)
    target = _norm(candidate)

    # 黑名单（先于白名单，保证即使误配也无法触碰系统目录）
    reason = _deny_reason(target)
    if reason:
        return None, {"error": reason, "path": raw}

    # 若目标已存在，用 realpath 复检，防止符号链接绕过
    if os.path.exists(target):
        real = os.path.realpath(target)
        reason = _deny_reason(real)
        if reason:
            return None, {"error": reason, "path": raw}
        if not any(_is_within(real, r) for r in roots):
            return None, {"error": f"路径越权：{raw} 不在可访问目录内", "allowed_roots": roots}
        return real, None

    # 不存在（新建场景）：校验父目录
    parent = os.path.dirname(target) or target
    if os.path.exists(parent):
        parent = os.path.realpath(parent)
    reason = _deny_reason(parent)
    if reason:
        return None, {"error": reason, "path": raw}
    if not any(_is_within(parent, r) for r in roots):
        return None, {"error": f"路径越权：{raw} 不在可访问目录内", "allowed_roots": roots}
    return target, None


# --------------------------------------------------------------------------
# 通用辅助
# --------------------------------------------------------------------------


def _fmt_size(n: int) -> str:
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return f"{n:.0f}{unit}" if unit == "B" else f"{n:.1f}{unit}"
        n /= 1024.0
    return f"{n}B"


def _fmt_time(ts: float) -> str:
    return datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M")


def _entry_info(path: str) -> dict:
    try:
        st = os.stat(path)
    except OSError:
        return {"name": os.path.basename(path), "error": "无法读取"}
    is_dir = os.path.isdir(path)
    return {
        "name": os.path.basename(path) or path,
        "path": path,
        "type": "dir" if is_dir else "file",
        "ext": "" if is_dir else os.path.splitext(path)[1].lower(),
        "size": _fmt_size(st.st_size),
        "size_bytes": st.st_size,
        "modified": _fmt_time(st.st_mtime),
    }


def _decode(raw: bytes) -> str:
    for enc in ("utf-8", "utf-8-sig", "gbk", "gb18030", "latin-1"):
        try:
            return raw.decode(enc)
        except (UnicodeDecodeError, LookupError):
            continue
    return raw.decode("utf-8", errors="replace")


# --------------------------------------------------------------------------
# Level 1：读取类工具
# --------------------------------------------------------------------------


async def run_file_list(args: dict, ctx) -> dict:
    """列出目录内容（只读）。"""
    path, err = resolve_path(str(args.get("path", "")), default_root=True)
    if err:
        return err
    if not os.path.isdir(path):
        return {"error": f"不是目录：{path}"}

    recursive = bool(args.get("recursive", False))
    max_depth = int(args.get("depth", 2) or 2)
    limit = min(int(args.get("limit", settings.fs_max_entries) or 300), settings.fs_max_entries)

    items: list[dict] = []
    truncated = False

    if recursive:
        base_depth = path.rstrip(os.sep).count(os.sep)
        for dirpath, dirnames, filenames in os.walk(path):
            depth = dirpath.rstrip(os.sep).count(os.sep) - base_depth
            if depth >= max_depth:
                dirnames[:] = []
            for name in dirnames + filenames:
                if len(items) >= limit:
                    truncated = True
                    break
                items.append(_entry_info(os.path.join(dirpath, name)))
            if truncated:
                break
    else:
        try:
            names = sorted(os.listdir(path), key=lambda n: (not os.path.isdir(os.path.join(path, n)), n.lower()))
        except OSError as e:
            return {"error": f"无法读取目录：{e}"}
        for name in names:
            if len(items) >= limit:
                truncated = True
                break
            items.append(_entry_info(os.path.join(path, name)))

    dir_count = sum(1 for i in items if i.get("type") == "dir")
    return {
        "path": path,
        "count": len(items),
        "dir_count": dir_count,
        "file_count": len(items) - dir_count,
        "truncated": truncated,
        "items": items,
    }


def _read_csv(raw: bytes, ext: str, max_bytes: int) -> dict:
    text = _decode(raw[:max_bytes])
    delim = "\t" if ext == ".tsv" else ","
    rows = list(csv.reader(io.StringIO(text), delimiter=delim))
    rows = [r for r in rows if any(c.strip() for c in r)]
    head = rows[0] if rows else []
    preview = rows[:51]  # 表头 + 50 行
    lines = ["\t".join(head)]
    lines += ["\t".join(r) for r in preview[1:]]
    return {
        "format": "table",
        "columns": head,
        "rows": len(rows) - 1 if rows else 0,
        "preview_rows": len(preview) - 1 if preview else 0,
        "content": "\n".join(lines),
    }


def _read_docx(path: str) -> dict:
    try:
        from docx import Document  # type: ignore
    except ImportError:
        return {"error": "未安装 python-docx，无法读取 Word 文档。请执行 pip install python-docx"}
    doc = Document(path)
    paras = [p.text for p in doc.paragraphs if p.text.strip()]
    tables_txt: list[str] = []
    for t in doc.tables[:5]:
        for row in t.rows[:20]:
            tables_txt.append(" | ".join(c.text.strip() for c in row.cells))
    return {
        "format": "docx",
        "paragraphs": len(paras),
        "tables": len(doc.tables),
        "content": "\n".join(paras),
        "table_preview": "\n".join(tables_txt),
    }


def _read_xlsx(path: str) -> dict:
    try:
        from openpyxl import load_workbook  # type: ignore
    except ImportError:
        return {"error": "未安装 openpyxl，无法读取 Excel。请执行 pip install openpyxl"}
    wb = load_workbook(path, read_only=True, data_only=True)
    sheets = []
    for ws in wb.worksheets[:5]:
        rows = []
        for i, row in enumerate(ws.iter_rows(values_only=True)):
            if i >= 51:
                break
            rows.append(["" if c is None else str(c) for c in row])
        sheets.append({
            "name": ws.title,
            "dims": f"{ws.max_row}x{ws.max_column}",
            "preview": "\n".join(" | ".join(r) for r in rows),
        })
    wb.close()
    return {"format": "xlsx", "sheets": sheets, "sheet_count": len(wb.sheetnames)}


def _read_pdf(path: str, max_pages: int = 20) -> dict:
    try:
        from pypdf import PdfReader  # type: ignore
    except ImportError:
        return {"error": "未安装 pypdf，无法读取 PDF。请执行 pip install pypdf"}
    reader = PdfReader(path)
    pages = []
    for i, page in enumerate(reader.pages[:max_pages]):
        try:
            pages.append(page.extract_text() or "")
        except Exception:  # noqa: BLE001
            pages.append("")
    return {
        "format": "pdf",
        "pages": len(reader.pages),
        "read_pages": len(pages),
        "content": "\n\n".join(pages).strip(),
    }


async def run_file_read(args: dict, ctx) -> dict:
    """读取文件内容，按扩展名自动选择解析器（只读）。"""
    path, err = resolve_path(str(args.get("path", "")))
    if err:
        return err
    if not os.path.isfile(path):
        return {"error": f"文件不存在：{path}"}

    ext = os.path.splitext(path)[1].lower()
    size = os.path.getsize(path)
    max_bytes = min(int(args.get("max_bytes", settings.fs_max_read_bytes) or 0) or settings.fs_max_read_bytes,
                    settings.fs_max_read_bytes)
    meta = {"path": path, "name": os.path.basename(path), "ext": ext,
            "size": _fmt_size(size), "size_bytes": size, "modified": _fmt_time(os.path.getmtime(path))}

    try:
        if ext in _PDF_EXT:
            data = _read_pdf(path)
        elif ext in _DOC_EXT:
            data = _read_docx(path)
        elif ext in _SHEET_EXT:
            data = _read_xlsx(path)
        elif ext in _TABLE_EXT:
            with open(path, "rb") as f:
                data = _read_csv(f.read(max_bytes), ext, max_bytes)
        elif ext in _TEXT_EXT or ext == "":
            with open(path, "rb") as f:
                raw = f.read(max_bytes)
            data = {"format": "text", "content": _decode(raw)}
        else:
            # 未知类型：先探测是否可解码为文本
            with open(path, "rb") as f:
                raw = f.read(min(max_bytes, 8192))
            try:
                text = raw.decode("utf-8")
                data = {"format": "text", "content": _decode(open(path, "rb").read(max_bytes))}
            except UnicodeDecodeError:
                data = {
                    "format": "binary",
                    "note": f"二进制文件（.{ext.lstrip('.') or 'unknown'}），暂不支持内容解析",
                    "content": "",
                }
    except Exception as e:  # noqa: BLE001
        return {"error": f"读取失败：{e}", **meta}

    content = data.get("content", "")
    if isinstance(content, str) and len(content) > 40000:
        data["content"] = content[:40000]
        data["truncated"] = True
    return {**meta, **data}


async def run_file_info(args: dict, ctx) -> dict:
    """查看文件/目录元信息（只读）。"""
    path, err = resolve_path(str(args.get("path", "")), default_root=True)
    if err:
        return err
    if not os.path.exists(path):
        return {"error": f"路径不存在：{path}"}
    return _entry_info(path)


async def run_file_search(args: dict, ctx) -> dict:
    """按文件名或文件内容搜索（只读）。

    - keyword 为空 -> 列出目录
    - content=true -> 在文本文件内容中检索关键字
    """
    keyword = str(args.get("keyword", "")).strip()
    sub, err = resolve_path(str(args.get("path", "")), default_root=True)
    if err:
        return err
    if not os.path.isdir(sub):
        return {"error": f"不是目录：{sub}"}

    in_content = bool(args.get("content", False))
    max_depth = int(args.get("depth", 3) or 3)
    limit = min(int(args.get("limit", 50) or 50), settings.fs_max_entries)

    matches: list[dict] = []
    base_depth = sub.rstrip(os.sep).count(os.sep)
    try:
        for dirpath, dirnames, filenames in os.walk(sub):
            depth = dirpath.rstrip(os.sep).count(os.sep) - base_depth
            if depth >= max_depth:
                dirnames[:] = []
            # 跳过隐藏/系统目录
            dirnames[:] = [d for d in dirnames if not d.startswith(".") and d.lower() not in
                           ("node_modules", "__pycache__", ".git", "venv", ".venv", "dist", "build")]
            for fn in filenames:
                full = os.path.join(dirpath, fn)
                if not keyword:
                    matches.append({**_entry_info(full), "match": "listed"})
                elif keyword.lower() in fn.lower():
                    matches.append({**_entry_info(full), "match": "filename"})
                elif in_content and os.path.splitext(fn)[1].lower() in _TEXT_EXT:
                    try:
                        with open(full, "rb") as f:
                            text = _decode(f.read(200000))
                        if keyword.lower() in text.lower():
                            idx = text.lower().find(keyword.lower())
                            snippet = text[max(0, idx - 60): idx + 100].replace("\n", " ")
                            matches.append({**_entry_info(full), "match": "content", "snippet": snippet})
                    except OSError:
                        pass
                if len(matches) >= limit:
                    break
            if len(matches) >= limit:
                break
    except Exception as e:  # noqa: BLE001
        return {"error": f"搜索失败：{e}"}

    return {
        "keyword": keyword,
        "path": sub,
        "in_content": in_content,
        "count": len(matches),
        "truncated": len(matches) >= limit,
        "results": matches,
    }


# --------------------------------------------------------------------------
# Level 2：改动类工具（需确认）
# --------------------------------------------------------------------------


async def run_file_write(args: dict, ctx) -> dict:
    """写入/追加文本文件（需确认）。"""
    if not settings.fs_allow_write:
        return {"error": "写入操作已被配置禁用（FS_ALLOW_WRITE=false）"}
    path, err = resolve_path(str(args.get("path", "")))
    if err:
        return err

    content = args.get("content", "")
    if content is None:
        return {"error": "缺少 content 参数"}
    content = str(content)
    append = bool(args.get("append", False))

    parent = os.path.dirname(path)
    if parent and not os.path.isdir(parent):
        try:
            os.makedirs(parent, exist_ok=True)
        except OSError as e:
            return {"error": f"创建父目录失败：{e}"}

    existed = os.path.exists(path)
    try:
        with open(path, "a" if append else "w", encoding="utf-8") as f:
            f.write(content)
    except OSError as e:
        return {"error": f"写入失败：{e}"}

    return {
        "path": path,
        "operation": "append" if append else "write",
        "existed_before": existed,
        "bytes_written": len(content.encode("utf-8")),
        "size": _fmt_size(os.path.getsize(path)),
    }


async def run_file_mkdir(args: dict, ctx) -> dict:
    """创建目录（需确认）。"""
    if not settings.fs_allow_write:
        return {"error": "写入操作已被配置禁用（FS_ALLOW_WRITE=false）"}
    path, err = resolve_path(str(args.get("path", "")))
    if err:
        return err
    if os.path.exists(path):
        return {"path": path, "created": False, "note": "目录已存在"}
    try:
        os.makedirs(path, exist_ok=True)
    except OSError as e:
        return {"error": f"创建目录失败：{e}"}
    return {"path": path, "created": True}


async def run_file_move(args: dict, ctx) -> dict:
    """移动或重命名文件/目录（需确认）。"""
    if not settings.fs_allow_write:
        return {"error": "移动操作已被配置禁用（FS_ALLOW_WRITE=false）"}
    src, err = resolve_path(str(args.get("src", "")))
    if err:
        return err
    if not os.path.exists(src):
        return {"error": f"源路径不存在：{src}"}

    dst_raw = str(args.get("dst", "")).strip()
    if not dst_raw:
        return {"error": "缺少 dst 参数"}
    # dst 若为已存在目录，则移动到该目录下
    dst_probe, err2 = resolve_path(dst_raw)
    if err2:
        # 允许目标为「同目录新名称」的简写
        alt = os.path.join(os.path.dirname(src), dst_raw)
        dst_probe, err3 = resolve_path(alt)
        if err3:
            return err2
    dst = dst_probe

    if os.path.isdir(dst) and not dst_raw.endswith(("/", "\\")):
        dst = os.path.join(dst, os.path.basename(src))

    if os.path.abspath(src) == os.path.abspath(dst):
        return {"error": "源与目标相同"}
    if os.path.exists(dst):
        return {"error": f"目标已存在，拒绝覆盖：{dst}"}

    parent = os.path.dirname(dst)
    if parent and not os.path.isdir(parent):
        try:
            os.makedirs(parent, exist_ok=True)
        except OSError as e:
            return {"error": f"创建目标目录失败：{e}"}

    try:
        os.rename(src, dst)
        operation = "rename" if os.path.dirname(src) == os.path.dirname(dst) else "move"
    except OSError:
        try:
            import shutil
            shutil.move(src, dst)
            operation = "move"
        except Exception as e:  # noqa: BLE001
            return {"error": f"移动失败：{e}"}

    return {"src": src, "dst": dst, "operation": operation}


async def run_file_open(args: dict, ctx) -> dict:
    """用系统默认程序打开文件/目录/网址（需确认，会启动外部程序）。"""
    raw = str(args.get("path", "")).strip()
    if raw.startswith(("http://", "https://")):
        target, err = raw, None
    else:
        target, err = resolve_path(raw)
    if err:
        return err
    if not (target.startswith("http") or os.path.exists(target)):
        return {"error": f"路径不存在：{target}"}

    try:
        if sys.platform.startswith("win"):
            os.startfile(target)  # type: ignore[attr-defined]
        elif sys.platform == "darwin":
            subprocess.Popen(["open", target])
        else:
            subprocess.Popen(["xdg-open", target])
    except Exception as e:  # noqa: BLE001
        return {"error": f"打开失败：{e}"}
    return {"path": target, "opened": True}


# --------------------------------------------------------------------------
# Level 3：破坏类工具（必须确认 + 只能回收站）
# --------------------------------------------------------------------------

_MAX_TRASH_PER_CALL = 10


def _send_to_trash(path: str) -> tuple[bool, str]:
    """把路径送入系统回收站，返回 (成功, 方式/错误)。"""
    # 优先 send2trash（跨平台，Windows 走系统回收站 API）
    try:
        from send2trash import send2trash  # type: ignore
        send2trash(path)
        return True, "send2trash"
    except ImportError:
        pass
    except Exception as e:  # noqa: BLE001
        return False, f"send2trash 失败：{e}"

    # Windows 回退：PowerShell Shell.Application
    if sys.platform.startswith("win"):
        ps = (
            "Add-Type -AssemblyName Microsoft.VisualBasic;"
            "[Microsoft.VisualBasic.FileIO.FileSystem]::DeleteFile("
            "$env:TRASH_TARGET,'OnlyErrorDialogs','SendToRecycleBin')"
        )
        ps_dir = (
            "Add-Type -AssemblyName Microsoft.VisualBasic;"
            "[Microsoft.VisualBasic.FileIO.FileSystem]::DeleteDirectory("
            "$env:TRASH_TARGET,'OnlyErrorDialogs','SendToRecycleBin')"
        )
        cmd = ps_dir if os.path.isdir(path) else ps
        env = {**os.environ, "TRASH_TARGET": path}
        try:
            r = subprocess.run(
                ["powershell", "-NoProfile", "-NonInteractive", "-Command", cmd],
                capture_output=True, timeout=60, env=env,
            )
            if r.returncode == 0:
                return True, "powershell-recyclebin"
            return False, (r.stderr or b"").decode("utf-8", "ignore")[:300] or "PowerShell 删除失败"
        except Exception as e:  # noqa: BLE001
            return False, f"PowerShell 调用失败：{e}"

    return False, "当前环境无可用回收站机制（未安装 send2trash）"


async def run_file_trash(args: dict, ctx) -> dict:
    """把文件/目录移入系统回收站（Level 3，可恢复）。"""
    raw_paths = args.get("paths") or ([args.get("path")] if args.get("path") else [])
    if not raw_paths:
        return {"error": "缺少 paths 参数"}
    if len(raw_paths) > _MAX_TRASH_PER_CALL:
        return {"error": f"单次最多删除 {_MAX_TRASH_PER_CALL} 个路径（当前 {len(raw_paths)} 个），请分批处理"}

    roots = [os.path.normcase(r) for r in settings.fs_roots]
    results = []
    trashed = 0

    for raw in raw_paths:
        target, err = resolve_path(str(raw))
        if err:
            results.append({"path": raw, "ok": False, "error": err.get("error")})
            continue

        # 禁止删除白名单根目录本身
        np = os.path.normcase(target)
        if np in roots:
            results.append({"path": target, "ok": False, "error": "禁止删除可访问目录的根目录"})
            continue

        if not os.path.exists(target):
            results.append({"path": target, "ok": False, "error": "路径不存在"})
            continue

        ok, info = _send_to_trash(target)
        if ok:
            trashed += 1
            results.append({"path": target, "ok": True, "method": info, "recoverable": True})
        else:
            results.append({"path": target, "ok": False, "error": info})

    return {
        "requested": len(raw_paths),
        "trashed": trashed,
        "failed": len(raw_paths) - trashed,
        "recoverable": True,
        "note": "已删除项均进入系统回收站，可在回收站还原",
        "results": results,
    }


# --------------------------------------------------------------------------
# 工具注册
# --------------------------------------------------------------------------

TOOLS = [
    Tool(
        name="file_list",
        description="列出电脑上某个目录的文件与子目录（名称/类型/大小/修改时间），支持递归。只读操作。",
        level=1,
        parameters={
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "目录路径（绝对路径，或相对可访问目录）；留空则列出默认目录"},
                "recursive": {"type": "boolean", "description": "是否递归子目录，默认 false"},
                "depth": {"type": "integer", "description": "递归深度，默认 2"},
                "limit": {"type": "integer", "description": "最多返回条数，默认 300"},
            },
        },
        handler=run_file_list,
    ),
    Tool(
        name="file_read",
        description="读取文件内容，自动解析 txt/md/json/csv/tsv/docx/xlsx/pdf/html/代码文件等格式。只读操作。",
        level=1,
        parameters={
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "文件路径"},
                "max_bytes": {"type": "integer", "description": "最大读取字节数（默认 200000）"},
            },
            "required": ["path"],
        },
        handler=run_file_read,
    ),
    Tool(
        name="file_info",
        description="查看文件或目录的详细元信息（大小、类型、修改时间）。只读操作。",
        level=1,
        parameters={
            "type": "object",
            "properties": {"path": {"type": "string", "description": "文件或目录路径"}},
        },
        handler=run_file_info,
    ),
    Tool(
        name="file_search",
        description="按文件名或文件内容关键字搜索电脑上的文件。只读操作。",
        level=1,
        parameters={
            "type": "object",
            "properties": {
                "keyword": {"type": "string", "description": "搜索关键字，留空则列出全部文件"},
                "path": {"type": "string", "description": "搜索的起始目录"},
                "content": {"type": "boolean", "description": "是否同时搜索文件内容，默认 false"},
                "depth": {"type": "integer", "description": "搜索深度，默认 3"},
                "limit": {"type": "integer", "description": "最多返回条数，默认 50"},
            },
        },
        handler=run_file_search,
    ),
    Tool(
        name="file_write",
        description="写入或追加文本文件到电脑（需用户确认）。会自动创建父目录。",
        level=2,
        parameters={
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "文件路径"},
                "content": {"type": "string", "description": "要写入的内容"},
                "append": {"type": "boolean", "description": "true 为追加，false 为覆盖写入"},
            },
            "required": ["path", "content"],
        },
        handler=run_file_write,
    ),
    Tool(
        name="file_mkdir",
        description="在电脑上创建新目录（需用户确认）。",
        level=2,
        parameters={
            "type": "object",
            "properties": {"path": {"type": "string", "description": "要创建的目录路径"}},
            "required": ["path"],
        },
        handler=run_file_mkdir,
    ),
    Tool(
        name="file_move",
        description="移动或重命名电脑上的文件/目录（需用户确认）。目标已存在时拒绝覆盖。",
        level=2,
        parameters={
            "type": "object",
            "properties": {
                "src": {"type": "string", "description": "源路径"},
                "dst": {"type": "string", "description": "目标路径或新名称"},
            },
            "required": ["src", "dst"],
        },
        handler=run_file_move,
    ),
    Tool(
        name="file_open",
        description="用系统默认程序打开文件、目录或网页（需用户确认，会启动外部程序）。",
        level=2,
        parameters={
            "type": "object",
            "properties": {"path": {"type": "string", "description": "文件/目录路径或 http(s) 网址"}},
            "required": ["path"],
        },
        handler=run_file_open,
    ),
    Tool(
        name="file_trash",
        description="把文件/目录移入系统回收站（需用户明确确认）。删除项可从回收站还原，单次最多 10 个。",
        level=3,
        parameters={
            "type": "object",
            "properties": {
                "paths": {"type": "array", "items": {"type": "string"}, "description": "要删除的路径列表（最多 10 个）"},
                "path": {"type": "string", "description": "单个路径（paths 的简化写法）"},
            },
        },
        handler=run_file_trash,
    ),
]
