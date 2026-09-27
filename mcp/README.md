# mcp/

按规范 §15 / §17 / §18，本目录用于放置独立的 MCP 工具服务。

**当前实现位置（已随后端运行）**：`apps/api/app/services/mcp/`

- `browser/`  → `tools/web_tools.py`（web_search / web_open，真实联网）
- `filesystem/`→ `tools/file_tools.py`（file_read / file_search，沙箱白名单）
- `github/`  → `tools/github_tools.py`（github_search / github_file）
- `docker/`  → 预留（docker_exec / docker_logs，需白名单 + 二次确认，见 §18）

**V2 预留工具（§17，待实现）**：`docker_exec` / `docker_logs` / `nas_file` / `nas_search` /
`ssh` / `browser_automation` / `comfyui` / `vidu_video` / `image_generation`。

> 新增工具：在 `apps/api/app/services/mcp/tools/` 新建模块并导出 `TOOLS` 列表（含 `level` 1/2/3），
> 于 `router.py` 末尾 import 注册即可，Router 自动纳入权限分级与审计。
