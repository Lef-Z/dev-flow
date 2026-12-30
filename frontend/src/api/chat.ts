// 对话相关的接口封装，与后端 api/routes/chat.py 一一对应：
//   GET    /chat/conversationList  会话列表（分页）
//   GET    /chat/history           会话历史（offset 为绝对消息 index）
//   POST   /chat/new               新建会话（只建会话 + system，不跑 agent）
//   POST   /chat                   发送消息 / 带工具结果继续对话（user_message 可为 null）
//   POST   /chat/stream            同上，但以 SSE 流式返回，前端据此做打字机效果
//   POST   /chat/toolConfirm       确认或拒绝单个工具调用
//   POST   /chat/compact           压缩当前会话的上下文（条件不满足时后端不执行，result 为 false）
//   DELETE /chat/delete/{id}       软删除会话

import { http } from './client'
import { postSse } from './stream'
import type {
  ChatStreamEvent,
  CompactResponse,
  Conversation,
  HistoryResponse,
  PageResponse,
  ToolConfirmResponse,
} from '../types/chat'

const DEFAULT_PROVIDER = 'cannbot'
const HISTORY_PAGE_SIZE = 100

export const chatApi = {
  // 列表默认取 100 条：当前场景会话数不多，一次拉完避免侧边栏分页
  listConversations(page = 1, size = 100): Promise<PageResponse<Conversation>> {
    return http.get<PageResponse<Conversation>>(`/chat/conversationList?page=${page}&size=${size}`)
  },

  // workspace 必须是已存在的目录（后端会校验并解析为绝对路径）
  createConversation(workspace: string, agentName = 'base'): Promise<{ conversation_id_str: string; workspace: string }> {
    return http.post<{ conversation_id_str: string; workspace: string }>('/chat/new', {
      agent_name: agentName,
      workspace,
    })
  },

  // offset 是绝对消息 index，不是页码；调用方负责计算窗口起点
  getHistory(conversationId: string, offset: number, limit = HISTORY_PAGE_SIZE): Promise<HistoryResponse> {
    const params = new URLSearchParams({
      conversation_id_str: conversationId,
      offset: String(offset),
      limit: String(limit),
    })
    return http.get<HistoryResponse>(`/chat/history?${params}`)
  },

  // userMessage 传 null 表示「工具确认后继续对话」，后端不会新增用户消息
  sendMessage(conversationId: string, userMessage: string | null): Promise<HistoryResponse> {
    return http.post<HistoryResponse>('/chat', {
      conversation_id_str: conversationId,
      user_message: userMessage,
      provider: DEFAULT_PROVIDER,
    })

  },

  // 流式发送消息：逐事件回调，不返回聚合结果。
  // 每个事件的结构由 types/chat.ts 中的 ChatStreamEvent 定义，调用方用 switch(event.type) 分发
  streamMessage(
    conversationId: string,
    userMessage: string | null,
    onEvent: (event: ChatStreamEvent) => void,
    signal?: AbortSignal,
  ): Promise<void> {
    return postSse('/chat/stream', {
      conversation_id_str: conversationId,
      user_message: userMessage,
      provider: DEFAULT_PROVIDER,
    }, {
      onEvent: (event) => onEvent(event as ChatStreamEvent),
      signal,
    })
  },

  // 返回单个工具的执行结果（status + tool_result），前端用它更新对应卡片
  confirmTool(conversationId: string, toolCallId: string, confirm: boolean): Promise<ToolConfirmResponse> {
    return http.post<ToolConfirmResponse>('/chat/toolConfirm', {
      conversation_id_str: conversationId,
      tool_call_id: toolCallId,
      confirm,
    })
  },

  // 压缩会话上下文。只有消息数 / token 数达到阈值后端才会真正压缩，否则 result 为 false 并在 reason 中说明
  compactConversation(conversationId: string): Promise<CompactResponse> {
    return http.post<CompactResponse>('/chat/compact', {
      conversation_id_str: conversationId,
      provider: DEFAULT_PROVIDER,
    })
  },

  deleteConversation(conversationId: string): Promise<void> {
    return http.delete<void>(`/chat/delete/${conversationId}`)
  },
}
