#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""君芷 AI 助手工作台 · 一键启动脚本

负责：
  1. 环境自检（Python / Node）
  2. 首次运行自动创建虚拟环境并安装依赖
  3. 拉起后端（FastAPI）与前端（Vite）
  4. 等待服务就绪后自动打开浏览器

用法：
    python scripts/start.py            # 启动
    python scripts/start.py --no-open  # 启动但不打开浏览器
"""

from __future__ import annotations

import argparse
import glob
import os
import shutil
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
API_DIR = os.path.join(ROOT, "apps", "api")
WEB_DIR = os.path.join(ROOT, "apps", "web")
VENV_DIR = os.path.join(API_DIR, ".venv")

BACKEND_PORT = 8077
FRONTEND_PORT = 5173

IS_WIN = sys.platform.startswith("win")


# --------------------------------------------------------------------------
# 输出
# --------------------------------------------------------------------------

def say(msg: str = "") -> None:
    print(msg, flush=True)


def ok(msg: str) -> None:
    say(f"  [OK]   {msg}")


def warn(msg: str) -> None:
    say(f"  [警告] {msg}")


def fail(msg: str) -> None:
    say(f"  [错误] {msg}")


def title(msg: str) -> None:
    say()
    say(f"── {msg} " + "─" * max(0, 56 - len(msg)))


# --------------------------------------------------------------------------
# 环境探测
# --------------------------------------------------------------------------

def find_node() -> str | None:
    """查找可用的 node 可执行文件（PATH -> 常见安装位置 -> 托管运行时）。"""
    found = shutil.which("node")
    if found:
        return found

    candidates: list[str] = []
    if IS_WIN:
        candidates += [
            r"C:\Program Files\nodejs\node.exe",
            r"C:\Program Files (x86)\nodejs\node.exe",
        ]
        # 托管运行时（如有）
        home = os.path.expanduser("~")
        candidates += glob.glob(
            os.path.join(home, ".workbuddy", "binaries", "node", "versions", "*", "node.exe")
        )
    else:
        candidates += ["/usr/local/bin/node", "/usr/bin/node", "/opt/homebrew/bin/node"]

    for c in candidates:
        if os.path.isfile(c):
            return c
    return None


def port_in_use(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.6)
        return s.connect_ex(("127.0.0.1", port)) == 0


def http_ok(url: str, timeout: float = 2.0) -> bool:
    try:
        with urllib.request.urlopen(url, timeout=timeout) as r:
            return 200 <= r.status < 500
    except urllib.error.HTTPError:
        return True  # 服务已起，只是路径不对
    except Exception:  # noqa: BLE001
        return False


def wait_for(url: str, seconds: int, label: str) -> bool:
    deadline = time.time() + seconds
    while time.time() < deadline:
        if http_ok(url):
            return True
        time.sleep(0.8)
    warn(f"{label} 在 {seconds} 秒内未就绪，可能仍在启动中")
    return False


# --------------------------------------------------------------------------
# 依赖准备
# --------------------------------------------------------------------------

REQUIREMENTS = [
    "fastapi",
    "uvicorn[standard]",
    "sqlalchemy",
    "httpx",
    "python-multipart",
    "websockets",
    "python-docx",
    "openpyxl",
    "pypdf",
    "send2trash",
]


def venv_python() -> str:
    return os.path.join(VENV_DIR, "Scripts" if IS_WIN else "bin",
                        "python.exe" if IS_WIN else "python")


def ensure_backend() -> str | None:
    """确保后端虚拟环境与依赖就绪，返回可用的 python 路径。"""
    title("后端环境")

    py = venv_python()
    if not os.path.isfile(py):
        say("  首次运行，正在创建虚拟环境…")
        try:
            subprocess.run([sys.executable, "-m", "venv", VENV_DIR], check=True)
            ok(f"虚拟环境已创建：{os.path.relpath(VENV_DIR, ROOT)}")
        except subprocess.CalledProcessError as e:
            fail(f"创建虚拟环境失败：{e}")
            return None
    else:
        ok("虚拟环境已存在")

    # 检查关键依赖是否齐全
    check = subprocess.run(
        [py, "-c", "import fastapi, uvicorn, sqlalchemy, httpx, docx, openpyxl, pypdf, send2trash"],
        capture_output=True,
    )
    if check.returncode == 0:
        ok("依赖已就绪")
        return py

    say("  正在安装依赖（首次约需 1-3 分钟）…")
    subprocess.run([py, "-m", "pip", "install", "--quiet", "--upgrade", "pip"], check=False)
    r = subprocess.run([py, "-m", "pip", "install", "--quiet", *REQUIREMENTS])
    if r.returncode != 0:
        fail("依赖安装失败，请检查网络或手动执行：")
        say(f"    {py} -m pip install {' '.join(REQUIREMENTS)}")
        return None
    ok("依赖安装完成")
    return py


def ensure_frontend(node: str) -> bool:
    title("前端环境")
    if os.path.isdir(os.path.join(WEB_DIR, "node_modules")):
        ok("前端依赖已存在")
        return True

    say("  正在安装前端依赖（首次约需 1-3 分钟）…")
    npm = "npm.cmd" if IS_WIN else "npm"
    npm_path = shutil.which(npm)
    env = {**os.environ, "PATH": os.path.dirname(node) + os.pathsep + os.environ.get("PATH", "")}

    if npm_path:
        cmd = [npm_path, "install", "--no-audit", "--no-fund"]
    else:
        npm_cli = os.path.join(os.path.dirname(node), "node_modules", "npm", "bin", "npm-cli.js")
        if not os.path.isfile(npm_cli):
            fail("未找到 npm，请先安装 Node.js（含 npm）")
            return False
        cmd = [node, npm_cli, "install", "--no-audit", "--no-fund"]

    r = subprocess.run(cmd, cwd=WEB_DIR, env=env)
    if r.returncode != 0:
        warn("依赖安装返回非零状态，可能是原生二进制被安全软件占用，重试一次…")
        subprocess.run(cmd, cwd=WEB_DIR, env=env)
    ok("前端依赖安装完成")
    return True


# --------------------------------------------------------------------------
# 启动服务
# --------------------------------------------------------------------------

def spawn(title_: str, cmd: list[str], cwd: str, env: dict | None = None) -> subprocess.Popen:
    """在新控制台窗口启动进程（Windows），便于查看日志与单独关闭。"""
    kwargs: dict = {"cwd": cwd, "env": env or os.environ.copy()}
    if IS_WIN:
        kwargs["creationflags"] = subprocess.CREATE_NEW_CONSOLE  # type: ignore[attr-defined]
    return subprocess.Popen(cmd, **kwargs)


def main() -> int:
    parser = argparse.ArgumentParser(description="君芷 AI 助手工作台 · 启动器")
    parser.add_argument("--no-open", action="store_true", help="启动后不打开浏览器")
    parser.add_argument("--backend-only", action="store_true", help="只启动后端")
    args = parser.parse_args()

    say()
    say("=" * 62)
    say("        君芷 · AI 助手工作台   启动中")
    say("=" * 62)

    # 端口占用检查
    title("端口检查")
    for port, name in ((BACKEND_PORT, "后端"), (FRONTEND_PORT, "前端")):
        if port_in_use(port):
            warn(f"{name}端口 {port} 已被占用 —— 若上次未正常退出，可先运行 stop.bat")
        else:
            ok(f"{name}端口 {port} 可用")

    # 后端
    py = ensure_backend()
    if not py:
        fail("后端环境准备失败，已终止")
        return 1

    # 前端
    node = find_node()
    if not node and not args.backend_only:
        fail("未检测到 Node.js，请安装后重试：https://nodejs.org/")
        return 1
    if node and not args.backend_only:
        ensure_frontend(node)

    # 启动后端
    title("启动服务")
    # 首次运行时把 .env.example 复制为 .env，方便用户修改
    env_file = os.path.join(API_DIR, ".env")
    if not os.path.isfile(env_file):
        example = os.path.join(ROOT, ".env.example")
        if os.path.isfile(example):
            shutil.copyfile(example, env_file)
            ok("已生成配置文件 apps/api/.env（可按需修改，含 Key 与文件访问范围）")

    spawn("君芷-后端", [py, "-m", "uvicorn", "app.main:app",
                        "--host", "127.0.0.1", "--port", str(BACKEND_PORT)], API_DIR)
    ok(f"后端已启动（窗口标题：君芷-后端）")

    web_url = f"http://localhost:{FRONTEND_PORT}"
    if not args.backend_only:
        env = {**os.environ, "PATH": os.path.dirname(node) + os.pathsep + os.environ.get("PATH", "")}
        npm = "npm.cmd" if IS_WIN else "npm"
        npm_path = shutil.which(npm) or npm
        spawn("君芷-前端", [npm_path, "run", "dev"], WEB_DIR, env)
        ok("前端已启动（窗口标题：君芷-前端）")

    say()
    say("  正在等待服务就绪…")
    backend_ready = wait_for(f"http://127.0.0.1:{BACKEND_PORT}/api/health", 40, "后端")
    if backend_ready:
        ok("后端就绪")

    if not args.backend_only:
        if wait_for(web_url, 40, "前端"):
            ok("前端就绪")
        say()
        say(f"  访问地址： {web_url}")
        say(f"  接口文档： http://127.0.0.1:{BACKEND_PORT}/docs")
        if not args.no_open:
            try:
                import webbrowser
                webbrowser.open(web_url)
            except Exception:  # noqa: BLE001
                pass
    else:
        say()
        say(f"  接口文档： http://127.0.0.1:{BACKEND_PORT}/docs")

    say()
    say("=" * 62)
    say("  启动完成。关闭服务：运行 stop.bat，或直接关闭两个命令行窗口。")
    say("=" * 62)
    say()
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        say("\n已取消。")
        sys.exit(130)
