# AGENTS.md — AI 协作规范（君芷 AI 助手工作台）

本文件供 AI Coding Agent 与本项目协作时遵循。

## 项目一句话

本地 AI 助手工作台：动态数字人表现层 + FastAPI 决策层 + MCP 工具层 + Memory 数据层。
**零 Key 可跑（本地规则引擎兜底），配 Key 自动切真实模型。**

## 技术栈

- 前端：`apps/web` — React 19 + Vite + TypeScript + Tailwind CSS（深色玻璃拟态）
- 后端：`apps/api` — Python 3.12+ + FastAPI + SQLAlchemy 2.0 + WebSocket
- 模型：统一经 **OmniRoute / 任意 OpenAI 兼容网关**接入，按「功能场景」分配模型
- 数据：SQLite（默认）/ PostgreSQL + pgvector（生产）
- 部署：Docker Compose + Nginx

## 核心约定（改动前必读）

1. **可插拔 + 兜底**：LLM / 数字人 / 视觉 / 语音全部走 Provider 模式，缺 Key 时降级到本地实现，**绝不因为缺 Key 而让功能不可用**。
2. **不伪造结果**：工具失败就如实返回错误。搜索无结果时明确说明，不得编造内容。
3. **最小侵入**：优先就地修复与复用，不擅自重构或换框架。
4. **安全优先**：涉及文件写入/删除的改动，必须保留"白名单 + 分级确认 + 回收站"三重约束。
5. **默认中文**：面向用户的文案用简体中文，技术标识符用英文。
6. **模型名不写死**：代码里不出现具体平台模型名（如 `gpt-4o`），一律走 `配置/场景` 解析。
7. **密钥不进源码**：Key 只存在于 `.env`（已 gitignore）或 `app_settings` 表，GET 一律脱敏。

## 目录心智地图

```
apps/api/app/
  config.py              # 配置 + 安全策略（fs_roots 白名单、MCP_AUTO_APPROVE）
  main.py                # 应用入口（含日志配置，勿删 basicConfig）
  db.py / models.py      # 引擎与 9 张表
  schemas.py             # Pydantic 请求/响应
  api/
    routes.py            # REST：chat / vidu / tools / fs(roots|list|read|search)
    ws.py                # WebSocket：状态事件 / 工具事件 / confirm / message / 语音流
  services/
    agent.py             # AgentOrchestrator：状态机 + 工具编排 + 确认拦截
    llm.py               # LLM Provider + 本地规则引擎（_detect_mock_plan）
    memory.py            # 短期会话 + 长期记忆 + 审计
    tts.py               # 语音合成 Provider（edge / gateway / browser / mock）+ 切句 + 缓存 + 并发
    asr.py               # 语音识别 Provider（browser / local / gateway / mock），不猜：不可用就如实报因
    viseme.py            # 汉字 → 韵母 → 口型形状 (open/wide/round)；只在后端做（只有它拿得到逐词时间轴）
    realtime.py          # SpeechPipeline：把文本变成可边合成边播的事件流，随时可打断
    mcp/
      router.py          # 工具注册 / 权限分级 / 审计 / tool_catalog
      tools/
        fs_tools.py      # 9 个文件工具 + 三层安全校验
        web_tools.py     # 多引擎搜索（DDG → Bing → 百度）
        calculator.py / github_tools.py / image_tools.py
        avatar_tools.py  # avatar_control：LLM 侧形象控制（换装/换场景/转圈/镜头），只出意图，执行在前端
        reminder_tools.py # reminder_set/list/cancel：定时提醒落库；触发靠调度器不是工具
    reminders.py         # 提醒调度器（lifespan 后台任务，5s 扫描）+ 在线通道广播 + 离线补发

apps/web/src/
  App.tsx                # 主布局(数字人面板占 2/5 宽) + WS 事件处理 + 语音事件 + 确认流程 + 形象指令应用(applyAvatarPlan)
  api.ts                 # REST 封装 + AgentSocket（含自动重连 + interrupt/speak）
  types.ts               # 与后端对齐的类型
  lib/
    avatarAssets.ts      # 服装/场景清单 + 每套服装的嘴部标定(MouthCalib) + 多角度立绘(OutfitViews)
    avatarIntent.ts      # 自然语言形象指令解析（换装/换场景/转圈/镜头/复位），毫秒级、不依赖模型
    actionMeta.ts        # 情绪元数据 + 状态机中文标签
    speech.ts            # SpeechBus：播放队列 + Web Audio 分析 + 口型合成（真口型引擎）
  hooks/
    useRealtimeCall.ts   # 实时通话：VAD 自动断句 + 回声自激抑制 + 插话打断
  components/
    AvatarStage.tsx      # 数字人动画引擎（视差/呼吸/眨眼/实时口型/情绪/场景背景/镜头推拉/转身/说话推近）
    AvatarPanel.tsx      # 视频通话式面板：舞台铺满 + 浮动名牌/衣橱/通话条（控制条悬停浮现）
    RealtimeBar.tsx      # 通话状态条（接通/挂断/打断 + 电平 + 字幕）
    AgentPanel.tsx       # 工作台：状态机 / 对话 / 工具 / 来源卡片
    FilePanel.tsx        # 电脑文件浏览（只读）
    WardrobePanel.tsx    # 衣橱弹窗
    ConfirmDialog.tsx    # 高风险操作二次确认
    ToolsModal.tsx       # 工具能力清单
```

### 口型相关硬约定（改动前必读）

1. **`speech_end.reason === "done"` 表示「音频已全部送达 socket」，不是「已播完」。**
   前端收到 `done` **不得**掐断播放队列（后端推完音频时前端可能才播到第 1 段）；
   收尾交给 `speechBus` 队列耗尽时的 `onBusy(false)`。只有 `interrupted` / `error` 才立即 `stop()`。
   踩坑记录：早期版本在 `speech_end` 里无条件 `stop()`，把没播完的内容直接切断。

2. **`breath` 呼吸动画挂在 `AvatarStage` 四层的共同父级上**，不要单独挂底图。
   只挂底图时底图随呼吸浮动/缩放（最大约 1.3%），而口腔暗区与上下唇层不动 —— 暗区漂到嘴唇外面。

3. **嘴部标定跟着服装走，每套服装一份（`avatarAssets.ts` 的 `Outfit.mouth`，缺省 `DEFAULT_MOUTH`）。**
   口型三层绑死在具体立绘的构图上，换立绘必须重新标定，否则张嘴时暗区露到嘴唇外。
   改完只更新该服装的 `mouth` 字段，组件逻辑不动（`AvatarStage` 经 `mouthOf(outfit)` 取当前值）。

4. **嘴部坐标必须用像素法定标，不要肉眼读网格图。**
   唇缝 = **红色度峰值行与亮度局部极小的重合处**；嘴角左右端点定横向中心与宽度（`cavityW` 不得超嘴宽，否则暗区溢出嘴角）。
   ⚠️ 浅色立绘（如白衬衫）会让下半脸红度整体偏高、淹没唇缝信号 —— 单看红度峰会把唇缝读低
   （实测把 `0.304` 读成 `0.312`，暗区「长到下巴上」）。务必把候选值**离线复刻三层合成渲出来**对比确认
   （暗区上沿 = 唇缝行），再落到 `avatarAssets.ts`。

5. **口型 = 形状 × 幅度**：形状来自后端逐字口型帧（edge 的真实 WordBoundary 拆韵母），
   幅度来自前端 Web Audio 实时能量。两者相乘才是真口型；只用其一都会"一眼假"。

### 形象指令（换装/换场景/转圈）硬约定

1. **前端本地解析优先，后端 LLM 兜底，两者只执行一次。**
   `avatarIntent.parseAvatarIntent()` 做毫秒级本地解析（明确指令「动词+关键词」或裸话语才命中，避免误触发）；
   需要语义理解的句子由后端 `avatar_control` 工具出意图，执行仍在前端（前端才持有形象状态）。
   同一句话会走两条路，**用 `lastLocalAvatarAt` 时间戳去重**（本地执行后 5s 内忽略后端回传），否则「转个圈」会转两次。
2. **触发转身/换场景要同步把 `viewMode` 置为 `full`。**
   `AvatarStage` 内部与 `App` 都持有镜头状态；只改一处会让 `setViewMode("full")` 变成 no-op（值未变、不触发重渲染），
   之后「拉近一点」回不去特写。换场景也必须切全景 —— 半身立绘不透明且铺满舞台，特写模式下根本看不到房间背景。
3. **转身用序号触发，不用布尔量。** `turnSeq` 每次 +1 才能「连点连转」；布尔量第二次就失效了。
4. **形象素材生成别指望 `transparent` 背景** —— 图像模型会忽略它（返回白底 RGB）。
   改要「纯绿幕 #00FF00」再自行色度抠图。多视图设定表拆分用「峰谷法」（按三视图均布先验在理论边界附近找列投影极小值），
   别用「只保留最大连通分量」（会把较小的侧/背视图当噪点删掉）。
5. **默认镜头是全景；说话推近（speakZoom）是「回答时嘴形如真人」的实现方式。**
   口型三层只挂在半身立绘上，全身图的脸只有几十像素做不了嘴形 —— 所以她一开口（`isSpeaking`），
   全景就自动推近到半身特写；说完 1.4s（盖住句间停顿，防镜头来回跳）拉回全景。转身期间不推近。
   改这块逻辑时注意：rAF 循环与渲染层各有一处 `showFull` 计算，**两处都要**带 `!speakZoom`，且 rAF 依赖数组要含 `speakZoom`。

### 定时提醒硬约定

1. **调度器挂在应用 lifespan（`services/reminders.py`），不放 ws.py。**
   提醒必须在「用户没发消息」时也能触发；ws.py 的代码只活在连接存续期。
   ws.py 只负责在连接建立时 `add_channel`（回调 = 发 reminder 事件 + 走 SpeechPipeline 开口说）并在断开时移除。
2. **离线到点的提醒要补发，但有 24h 窗口。** `pending_delivery` 标记未送达；新连接 `deliver_pending` 补发并清标。
   没有窗口的话，打开页面会被一周前的旧提醒轰炸。
3. **时间为本机本地时间（naive datetime）。** 助手跑在用户自己机器上，与用户同时区；
   不要混用 `_utcnow`（models.py 里其他表用 UTC，唯独 reminders 表用本地时间，比较时别跨表混算）。
4. **once 触发即停用，daily 触发后顺延到未来**（`while run_at <= now: += 1day`，离线几天也不会连发补刀）。

## 如何验证（必须实际执行，不要只靠阅读）

```bash
# 后端全部测试（71 个）
cd apps/api && .venv/Scripts/python -m pytest tests/ -q

# 前端类型检查 + 构建
cd apps/web && npm run build
```

**端到端验证清单**（改动涉及链路时逐条跑）：

```bash
# 1) 健康检查与文件白名单
curl -s http://127.0.0.1:8077/api/health
curl -s http://127.0.0.1:8077/api/fs/roots

# 2) 模型网关是否真的能推理（这一步不能省：/v1/models 返回 200 不代表能推理）
curl -s -X POST http://127.0.0.1:8077/api/settings/ai-probe -H "Content-Type: application/json" -d '{}'
#    预期：{"ok":true, "provider":"<真实上游>", "latency_ms":...}

# 3) 场景分配是否生效（看每个功能实际用的模型与真实上游）
curl -s http://127.0.0.1:8077/api/usage/summary

# 4) 真实联网搜索
curl -s -X POST http://127.0.0.1:8077/api/chat \
  -H "Content-Type: application/json" \
  -d '{"message":"帮我搜索一下 AI Agent 最新进展","mode":"text"}'

# 5) 只读文件浏览（不传 session_id 会新建会话）
curl -s -X POST http://127.0.0.1:8077/api/chat \
  -H "Content-Type: application/json" \
  -d '{"message":"列出我桌面上的文件","mode":"text"}'
```

**实时语音链路验证**（改 TTS / 口型 / 通话时必跑）：

```bash
# 6) 语音链路总览：TTS/ASR 生效 provider、实时行为、缓存
curl -s http://127.0.0.1:8077/api/speech/status

# 7) 真合成自检（不能只看 200）：预期 provider=edge、bytes>0、marks>0、viseme_frames>0
curl -s -X POST http://127.0.0.1:8077/api/tts/probe \
  -H "Content-Type: application/json" -d '{}'

# 8) 音色清单（source=live 表示真的联网拉到）
curl -s http://127.0.0.1:8077/api/tts/voices

# 9) 音频端点：文件头应为 MPEG 帧头 \xff\xf3；越权 key 必须 404
curl -s http://127.0.0.1:8077/api/tts/audio/<key> --output /tmp/a.mp3
curl -s -o /dev/null -w "%{http_code}\n" "http://127.0.0.1:8077/api/tts/audio/../../app/config.py"  # 预期 404
```

WebSocket 语音事件流用 `apps/api/.venv/Scripts/python.exe` + `websockets` 客户端验证：
发 `{"type":"speak","content":"..."}`，应依次收到
`speech_plan` → `speech_segment`（含 `audio_url` 与 `marks[].frames` 逐字口型帧）→ `speech_end(reason=done)`；
中途发 `{"type":"interrupt"}` 必须收到 `speech_end(reason=interrupted)`。
**注意**：`done`（音频推完）与 `interrupted`（用户打断）是两件事，缓存命中时 `done` 会先到，两者同现是正常的。

浏览器侧口型验证（只能实机看，单测证明不了）：
用 `playwright-core` 打开 `/`，在页面里 `import("/src/lib/speech.ts")` 拿到同一 `speechBus` 单例，
观测 `busy` 时长与段音频 `durationMs` 是否相当（**相当=没被掐断**），并采样 `sample().open` 确认嘴在动。

> ⚠️ 后端 `/api/chat` 与 `/ws` 都依赖 `.env` 里的网关配置。
> 验证"配置是否生效"要看 **`ai_usage_log` 里的 model/provider**，不是看接口有没有返回 200。

浏览器侧用 `playwright-core`（`C:/Users/anyong/.workbuddy/binaries/node/workspace/node_modules`）
连本机 Chrome 可做真实渲染验证与截图。

## 新增一个 MCP 工具

1. 在 `services/mcp/tools/` 下新增或追加工具函数，返回 dict（失败返回 `{"error": ...}`）。
2. 用 `Tool(name=..., description=..., level=1|2|3, parameters={...}, handler=...)` 注册到该模块的 `TOOLS`。
3. 若新建文件，在 `router.py` 底部 import 并 `register_many`。
4. 涉及文件路径的必须复用 `fs_tools.resolve_path()`，不要自己拼路径。
5. 若是改动型操作给 `level=2`，破坏型给 `level=3`。
6. 补测试：功能 + 安全边界各至少一条。

## 已知坑（踩过的，别再踩）

1. **`__import__("app.models").Session` 是错的** —— `__import__` 对点分模块返回顶层包。
   正确写法：文件顶部 `from app.models import Session as SessionModel`。
   该 bug 会导致"带 session_id 的对话"全部失败，而"不传 session_id"的测试却通过。

2. **WebSocket 不要依赖 vite 的 `/ws` 代理** —— 部分版本下连接会握手中断。
   开发环境走 `apps/web/.env.development` 的 `VITE_WS_BASE` 直连后端；生产由 Nginx 反代。

3. **uvicorn 的异常若被 `except: return` 吞掉，排查会非常痛苦** ——
   `ws.py` 与 `main.py` 的日志配置是刻意保留的，单次请求失败只回传错误、不断开连接。

4. **不要用带非 ASCII 路径的 `.bat`/`.ps1`** —— 编码会破坏文件名。
   一键启动入口用纯 ASCII 的 `start.bat`，实际逻辑放在 `scripts/start.py`。

5. **Windows 上 `npm install` 会被安全软件锁文件（EBUSY）**，导致 esbuild / rollup 平台二进制缺失。
   重试安装，必要时补装 `@esbuild/win32-x64` 与 `@rollup/rollup-win32-x64-msvc`。

6. **搜索时不要采信 Bing** —— 无 Cookie 请求常返回非结果页（拿别的页面内容冒充结果）。
   `_search_bing` 因此加了 `b_algo` 结构性校验，校验不过直接返回空。

7. **Git Bash 调用原生 Windows 程序时 `/F` 会被改写成路径** —— 用 `taskkill //F //PID xxx`。

8. **`python-dotenv` 装了不等于 `.env` 会被读** —— 它只提供库，不会自动加载。
   `config.py` 顶部显式 `load_dotenv(path, override=False)` 是刻意保留的；
   曾长期存在"`.env` 全是摆设、改了没反应"的问题。路径是 `apps/api/app/../../.env`（即 `apps/api/.env`），
   注意别多退一层（多退一层会静默读不到）。

9. **测试必须显式关掉模型网关** —— `config.py` 会 `load_dotenv(override=False)`，
   若 `conftest.py` 不先占位 `AI_ENABLED=false`，`.env` 里的真实网关地址会被加载，
   导致单元测试真的发网络请求（既慢又不稳定）。

10. **落库设置会压过 `.env`** —— 这是设计（运行态优先），但改配置时容易踩：
    在界面保存过 `ai_models` 之后，`.env` 里再改 `AI_MODELS` 就不生效了。
    排查"配置改了没反应"时，**先查 `app_settings` 表**，别只盯源码和 `.env`。

11. **改模型相关配置后要验证「行为」而不是「回显」** —— 光看 `/api/settings` 返回对不算生效。
    查 `ai_usage_log` 里对应 `scenario` 的实际 `model` 与 `provider`（真实上游），才是硬证据。

12. **超时必须在收口处兜硬下限** —— `LLMProvider._openai_chat` 里 `max(timeout, 120.0)`。
    调用方（或前端设置）传小于 120 的值会绕过去，导致网关还在排队就被判定为故障。

## 配置中心约定

- 新增可运行时修改的配置，必须同时改三处：
  1. `config.Settings` 加字段（从 `os.getenv` 读默认值）
  2. `config.RUNTIME_KEYS` 加白名单条目（值 = 默认值类型，用于强类型还原）
  3. 若含密钥 → 加入 `config.SECRET_KEYS`（GET 脱敏 / PUT 遇 `****` 保留原值）
- 前端在 `types.ts` 的 `SystemSettings` 加字段，并在 `SettingsPanel.tsx` 对应分组加控件。
- 密钥类字段一律走「脱敏 + 遇占位符跳过」；**数组里的密钥**（如 `ai_models[].api_key`）
  要按 `id` 逐项还原，否则保存一次就把真 Key 覆盖成 `****xxxx`。
- 新增「功能场景」：在 `config.SCENARIOS` 登记 → 在真实调用点传 `scenario="<id>"`
  → 在 `SettingsPanel` 的「功能分配」自动出现（无需改前端枚举）。
  `agent._synth_scenario()` 是按工具前缀分流场景的收口，加新前缀改这里。

## 状态机与确认流程

状态链路：`IDLE → LISTENING → UNDERSTANDING → PLANNING → TOOL_CALLING → PROCESSING → RESPONDING → DONE`
异常：`ERROR → RECOVERY`

高风险工具拦截：`router.call` 返回 `needs_confirmation` → Agent 推送 `{type:"confirm"}` 事件 →
前端弹 `ConfirmDialog` → 用户点允许 → 前端带 `confirmed=true, resend=true` 重发 →
`resend=true` 时后端不重复写入历史。

## 交付要求

改完必须说明：**完成内容 / 修改文件 / 验证结果 / 剩余问题及下一步**。
不能实际验证的部分要明确标注，不得声称"已测试通过"。
