import { AgentState, AvatarAction } from "../types";

export interface ActionMeta {
  label: string;
  emoji: string;
  color: string;
}

/** 数字人动作 -> 展示元信息（君芷表情语汇） */
export const ACTION_META: Record<AvatarAction, ActionMeta> = {
  idle: { label: "待机", emoji: "🌸", color: "#93c5fd" },
  greeting: { label: "问候", emoji: "👋", color: "#f9a8d4" },
  listening: { label: "聆听中", emoji: "👂", color: "#67e8f9" },
  thinking: { label: "思考中", emoji: "🤔", color: "#a78bfa" },
  searching: { label: "检索中", emoji: "🔍", color: "#c084fc" },
  working: { label: "处理中", emoji: "⚙️", color: "#60a5fa" },
  completed: { label: "已完成", emoji: "✨", color: "#34d399" },
  speaking: { label: "说话中", emoji: "💬", color: "#fb7185" },
  happy: { label: "开心", emoji: "😊", color: "#fbbf24" },
  confused: { label: "疑惑", emoji: "😕", color: "#f87171" },
  warning: { label: "注意", emoji: "⚠️", color: "#f59e0b" },
  error: { label: "出错", emoji: "💢", color: "#ef4444" },
};

/** Agent 状态机 -> 中文可读描述（展示给用户，不暴露内部推理） */
export const STATE_LABEL: Record<AgentState, string> = {
  IDLE: "待命中",
  LISTENING: "正在聆听",
  UNDERSTANDING: "理解需求",
  PLANNING: "规划任务",
  TOOL_CALLING: "调用工具",
  PROCESSING: "处理结果",
  RESPONDING: "组织回复",
  DONE: "已完成",
  ERROR: "出现异常",
  RECOVERY: "恢复处理",
};

export const STATE_ORDER: AgentState[] = [
  "UNDERSTANDING",
  "PLANNING",
  "TOOL_CALLING",
  "PROCESSING",
  "RESPONDING",
  "DONE",
];

export function getActionMeta(action: AvatarAction): ActionMeta {
  return ACTION_META[action] ?? ACTION_META.idle;
}
