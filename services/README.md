# services/

按规范 §23，本目录用于放置可独立部署的服务规格。

**实际实现位置（可运行）**：`apps/api/app/services/`

- `agent/`  → `apps/api/app/services/agent.py`（AgentOrchestrator + 状态机 + System Prompt）
- `vidu/`  → `apps/api/app/services/vidu.py`（ViduService 接入层，Demo + 真实骨架）
- `vision/`→ `apps/api/app/services/vision.py`（VisionProvider 可插拔）
- `speech/`→ `apps/api/app/services/speech.py`（ASR/TTS 可插拔）
- `memory/`→ `apps/api/app/services/memory.py`（短期/长期记忆 + 审计）
- `mcp/`  → `apps/api/app/services/mcp/`（Router + tools）

> 设计上服务与 API 一起打包进 FastAPI 单体，降低本地运行复杂度；如需独立微服务部署，可将对应模块抽取为独立进程并通过内部 RPC/MCP 通信。
