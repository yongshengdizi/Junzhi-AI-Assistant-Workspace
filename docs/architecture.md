# 架构说明（Vidu S2 AI 助手 V1.0）

## 数据流总览

```
┌──────────────────────────────┐
│        Vidu S2 表现层         │  apps/web AvatarPanel + services/vidu
│  数字人 / 表情 / 动作 / 语音   │
└──────────────┬───────────────┘
               │ WebSocket 控制指令 + RTC 媒体
┌──────────────▼───────────────┐
│        AI Agent 决策层        │  services/agent Orchestrator + 状态机
│  LLM / Vision / Planning      │
└──────────────┬───────────────┘
               │ 工具选择
┌──────────────▼───────────────┐
│        MCP 工具执行层         │  services/mcp Router（白名单 + 分级 + 审计）
│ browser / file / github / ... │
└──────────────┬───────────────┘
               │ 读写
┌──────────────▼───────────────┐
│        Memory 数据层          │  services/memory + SQLAlchemy
│ 用户记忆 / 对话 / 文件 / 知识库 │
└──────────────────────────────┘
```

## 关键设计决策

1. **Demo 兜底优先**：所有外部依赖（Vidu/LLM/Vision/语音）均实现 mock，缺失 Key 时自动降级，保证本地可验收。对应规范「API Key 不写死」「区域按配置切换」。
2. **状态机对用户友好**：前端只展示 UNDERSTANDING/PLANNING/TOOL_CALLING/PROCESSING/RESPONDING/DONE，不暴露内部推理（§6.3）。
3. **数字人动作映射**：Agent 状态 → Avatar 动作（thinking→思考, completed→点头, error→摇头），不让每句话触发夸张动作（§41）。
4. **最小权限与审计**：file_read 限定沙箱；工具分三级；每次调用落 tool_calls 表（§29/§31/§32）。
5. **故障转移**：LLMManager 在真实模型失败时回退 mock，主流程不中断（§35）。

## 实时通道

前端 `AgentSocket` 连 `/ws`：发送 `{type:"message", content}` → 后端流式回推 `{type:"state"|"tool"|"message"}`。
同时提供 REST `/api/chat` 同步接口，便于测试与非流式集成。

## 性能目标（§36）

- Web 首屏 < 2s（Vite 构建 gzip ~74KB JS）
- Agent 普通问题 < 3s（mock 模式实测百毫秒级；真实模型取决于供应商）
- Vidu 以实际 RTC/网络测量为准，不人为设固定延迟

## 验收映射（§49）

| 验收项 | 实现位置 | 状态 |
|--------|---------|------|
| A 数字人互动 | AvatarPanel + ViduService(Demo/真实) | Demo 占位 + 真实骨架 |
| B Agent 调工具 | AgentOrchestrator + MCPRouter | ✅ 实测 |
| C Vision 分析 | VisionProvider + image_analyze | mock + 可插拔 |
| D MCP Search/Browser/File | web/file tools | ✅ 实测（含真实搜索）|
| E Memory 存取 | MemoryService | ✅ |
| F 安全 | 密钥隔离 + 分级 + 审计 | ✅ |
