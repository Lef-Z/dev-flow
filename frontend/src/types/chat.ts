// 与后端 schemas/chat.py 对齐的 DTO。
// 字段名保持 snake_case 与后端一致，避免在请求 / 响应边界做额外转换。

// 会话状态：active 可发消息；pending 有工具待确认；error 异常；deleted 已软删除
export type ConversationStatus = 'active' | 'pending' | 'error' | 'deleted'

// 一次工具调用。后端会把 ToolMessage 的结果合并进所属 AIMessage 的 tool_calls，
// 所以前端只需要处理 human / ai 两种消息，工具单独渲染成卡片。
// status 含义：running 自动执行中（仅流式接口出现）；pending 等待用户确认；
// interrupted 该轮被中断、工具没有结果（仅 history 接口出现）；success / error 已执行完毕
export interface ToolCall {
  id: string
  name: string
  args: Record<string, unknown>
  status: 'success' | 'error' | 'pending' | 'running' | 'interrupted'
  tool_result: string | null
}

export interface ChatMessage {
  conversation_id: string | null
  // 会话内的绝对序号，用于排序和翻页去重
  index: number
  type: 'human' | 'ai'
  content: string | null
  tool_calls: ToolCall[]
  created_at: string
  // 仅前端使用：发送后立即展示的占位消息，接口返回后会被服务端数据替换
  optimistic?: boolean
}

export interface Conversation {
  id: string
  title: string
  status: ConversationStatus
  message_count: number
  agent_name: string
  workspace: string
  created_at: string
  updated_at: string
}

// FastAPI 通用分页响应
export interface PageResponse<T> {
  total: number
  page: number
  size: number
  pages: number
  items: T[]
}

export interface HistoryResponse {
  conversation_id_str: string
  status: ConversationStatus
  chat_messages: ChatMessage[]
}

// ---- /chat/stream 的 SSE 事件 ----
// 与后端 schemas/stream.py 一一对应。所有事件都通过 data: 字段传输，JSON 里的 type 区分事件类型

// 用户消息已落库，携带数据库中的真实 index
export interface UserMessageEvent {
  type: 'user_message'
  index: number
  content: string
  created_at: string
}

// 一条新的 AI 消息开始
export interface MessageStartEvent {
  type: 'message_start'
  index: number
  created_at: string
}

// AI 消息的文字片段
export interface ContentDeltaEvent {
  type: 'content_delta'
  index: number
  delta: string
}

// 一条 AI 消息结束，携带最终完整文本
export interface MessageEndEvent {
  type: 'message_end'
  index: number
  content: string
}

// 模型发起了工具调用
export interface ToolCallEvent {
  type: 'tool_call'
  index: number
  tool_call: ToolCall
}

// 单个工具处理完毕（成功 / 失败 / 待确认）
export interface ToolResultEvent {
  type: 'tool_result'
  index: number
  tool_call: ToolCall
}

export type FinishReason = 'completed' | 'pending' | 'max_iterations' | 'invalid_tool_calls_limit'

// 本轮对话结束
export interface DoneEvent {
  type: 'done'
  status: ConversationStatus
  finish_reason: FinishReason
}

// 运行期错误：响应头已发出，只能通过事件告知
export interface ErrorEvent {
  type: 'error'
  message: string
}

export type ChatStreamEvent =
  | UserMessageEvent
  | MessageStartEvent
  | ContentDeltaEvent
  | MessageEndEvent
  | ToolCallEvent
  | ToolResultEvent
  | DoneEvent
  | ErrorEvent

// toolConfirm 接口的返回：单个工具的执行结果
export interface ToolConfirmResponse extends ToolCall {}

// POST /chat/compact 的响应。result 为 false 时后端没有执行压缩，reason 说明原因（如消息数过少）
export interface CompactResponse {
  result: boolean
  reason: string
}

// 归一化后的接口错误：status 为 HTTP 状态码（网络不通时为 0），detail 为可直接展示的文案
export interface ApiError extends Error {
  status: number
  detail: string
}
