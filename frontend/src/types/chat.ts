// 与后端 schemas/chat.py 对齐的 DTO。
// 字段名保持 snake_case 与后端一致，避免在请求 / 响应边界做额外转换。

// 会话状态：active 可发消息；pending 有工具待确认；error 异常；deleted 已软删除
export type ConversationStatus = 'active' | 'pending' | 'error' | 'deleted'

// 一次工具调用。后端会把 ToolMessage 的结果合并进所属 AIMessage 的 tool_calls，
// 所以前端只需要处理 human / ai 两种消息，工具单独渲染成卡片
export interface ToolCall {
  id: string
  name: string
  args: Record<string, unknown>
  status: 'success' | 'error' | 'pending'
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

// toolConfirm 接口的返回：单个工具的执行结果
export interface ToolConfirmResponse extends ToolCall {}

// 归一化后的接口错误：status 为 HTTP 状态码（网络不通时为 0），detail 为可直接展示的文案
export interface ApiError extends Error {
  status: number
  detail: string
}
