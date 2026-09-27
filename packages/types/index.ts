// 全栈共享类型约定（与后端 app/schemas.py、前端 src/types.ts 对齐）
// 当前前端已内置 src/types.ts；此文件作为跨包契约参考。

export type AgentState =
  | "IDLE" | "LISTENING" | "UNDERSTANDING" | "PLANNING"
  | "TOOL_CALLING" | "PROCESSING" | "RESPONDING" | "DONE"
  | "ERROR" | "RECOVERY";

export type AvatarAction =
  | "thinking" | "searching" | "completed" | "warning" | "error" | "greeting";

export interface ToolSpec {
  name: string;
  description: string;
  level: 1 | 2 | 3;
  parameters: Record<string, unknown>;
}

export interface ChatRequest {
  session_id?: number;
  message: string;
  mode: "text" | "voice" | "image" | "file";
  confirm_tools?: boolean;
}

export interface WsEvent {
  type: "state" | "tool" | "message" | "error";
  state?: AgentState;
  action?: AvatarAction;
  name?: string;
  status?: string;
  result?: unknown;
  role?: string;
  content?: string;
}
