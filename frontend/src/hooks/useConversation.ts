// 单个会话的全部交互逻辑：历史加载 / 向上翻页 / 发送消息 / 工具确认。
// 后端的 chat 接口是非流式的，一次请求只返回「本轮新增」的消息，所以前端需要自己维护完整消息列表。

import { useCallback, useEffect, useRef, useState } from 'react'
import { chatApi } from '../api/chat'
import { getErrorMessage, isStatusError } from './useConversations'
import type { ChatMessage, Conversation, ConversationStatus } from '../types/chat'

// 每次从 history 接口拉取的最大条数，与后端 limit 上限（500）对齐，取 100 兼顾首屏速度与翻页次数
const HISTORY_LIMIT = 100

export interface UseConversationOptions {
  // 当前选中的会话；为 null 表示未选中任何会话（空状态页）
  conversation: Conversation | null
  // 消息发生变化后的回调，App 用它刷新侧边栏（首条消息会把标题从「默认会话」改掉）
  onMessagesChanged?: () => void
}

interface UseConversationResult {
  messages: ChatMessage[]
  // 会话状态：active 可发消息；pending 表示有工具等待确认，此时禁止发送
  status: ConversationStatus | null
  loadingHistory: boolean
  loadingMore: boolean
  // 是否还有更早的消息可以加载（用于显示「加载更早的消息」按钮）
  hasMoreHistory: boolean
  sending: boolean
  // 正在确认中的工具 id，用于禁用同一张卡片上的按钮并显示「执行中…」
  confirmingToolId: string | null
  error: string | null
  loadOlder: () => Promise<void>
  sendMessage: (text: string) => Promise<boolean>
  confirmTool: (toolCallId: string, confirm: boolean) => Promise<void>
  clearError: () => void
}

function mergeMessages(existing: ChatMessage[], incoming: ChatMessage[]): ChatMessage[] {
  // 以 index 为唯一键合并：后端向前翻页时会把 ToolMessage 所属的 AIMessage 一起带回，产生重叠，
  // 同一 index 以后到的数据为准即可去重
  const byIndex = new Map<number, ChatMessage>()
  for (const message of existing) {
    byIndex.set(message.index, message)
  }
  for (const message of incoming) {
    byIndex.set(message.index, message)
  }
  // 占位消息的 index 为负数，但必须始终排在列表末尾，等待被服务端消息替换
  return [...byIndex.values()].sort((a, b) => {
    if (a.optimistic !== b.optimistic) {
      return a.optimistic ? 1 : -1
    }
    return a.index - b.index
  })
}

function hasPendingToolCall(messages: ChatMessage[], exceptId?: string): boolean {
  // 判断是否还有未处理的工具调用；exceptId 用来排除当前刚处理的这一个
  return messages.some((message) => (
    message.type === 'ai' && message.tool_calls.some((call) => call.id !== exceptId && call.status === 'pending')
  ))
}

export function useConversation({ conversation, onMessagesChanged }: UseConversationOptions): UseConversationResult {
  // ---- 普通状态：会触发重新渲染 ----
  const [messages, setMessages] = useState<ChatMessage[]>([])
  const [status, setStatus] = useState<ConversationStatus | null>(null)
  const [loadingHistory, setLoadingHistory] = useState(false)
  const [loadingMore, setLoadingMore] = useState(false)
  const [hasMoreHistory, setHasMoreHistory] = useState(false)
  const [sending, setSending] = useState(false)
  const [confirmingToolId, setConfirmingToolId] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)

  // ---- ref 镜像：给异步回调读取「最新值」，且修改不会触发渲染 ----
  // 回调里如果直接依赖 state，闭包会捕获旧值；用 ref 可以在 useCallback 依赖不变的情况下读到最新状态
  const conversationRef = useRef(conversation)
  conversationRef.current = conversation
  // 乐观气泡使用负数 index，避免和后端真实消息的正数 index 冲突
  const optimisticIndexRef = useRef(-1)
  const sendingRef = useRef(sending)
  sendingRef.current = sending
  const messagesRef = useRef(messages)
  messagesRef.current = messages

  // 加载会话尾部历史。history 接口的 offset 是「绝对消息 index」而非页码，
  // 窗口为 [offset, offset + limit - 1]，所以要先用 message_count 算出尾部窗口的起点
  const loadHistory = useCallback(async (target: Conversation) => {
    setLoadingHistory(true)
    setError(null)
    try {
      // 历史接口的 offset 是绝对消息 index；首屏需要拿到尾部，所以从 message_count - limit 开始
      const offset = Math.max(0, target.message_count - HISTORY_LIMIT)
      const data = await chatApi.getHistory(target.id, offset)
      setMessages(data.chat_messages)
      setStatus(data.status)
      // 窗口右端固定为 offset + limit - 1，首屏只要 offset > 0 就说明左侧还有更早的消息
      setHasMoreHistory(data.chat_messages.length > 0 ? data.chat_messages[0].index > 1 : offset > 0)
    } catch (e) {
      setError(getErrorMessage(e))
    } finally {
      setLoadingHistory(false)
    }
  }, [])

  // 切换会话时清空旧消息并拉取新会话的尾部历史。
  // 依赖只写 conversation?.id 而不是 conversation 对象：列表刷新会产生新对象引用，但 id 不变则无需重载
  useEffect(() => {
    setMessages([])
    setStatus(null)
    setError(null)
    setHasMoreHistory(false)
    if (conversation) {
      void loadHistory(conversation)
    } else {
      setLoadingHistory(false)
    }
  }, [conversation?.id])

  // 向上翻页：从当前已加载的最小 index 继续向前取一页。
  // 后端会把窗口左端向前对齐到非 tool 消息，可能带回少量重叠，mergeMessages 会按 index 去重
  const loadOlder = useCallback(async () => {
    if (!conversation || loadingMore || loadingHistory || messages.length === 0) {
      return
    }
    const oldest = messages[0].index
    if (oldest <= 1) {
      setHasMoreHistory(false)
      return
    }
    setLoadingMore(true)
    try {
      const data = await chatApi.getHistory(conversation.id, Math.max(0, oldest - HISTORY_LIMIT))
      if (data.chat_messages.length === 0) {
        setHasMoreHistory(false)
      } else {
        setMessages((prev) => mergeMessages(prev, data.chat_messages))
        setHasMoreHistory(data.chat_messages[0].index > 1)
      }
    } catch (e) {
      setError(getErrorMessage(e))
    } finally {
      setLoadingMore(false)
    }
  }, [conversation, loadingMore, loadingHistory, messages])

  // 发送用户消息。返回值表示是否发送成功，Composer 据此决定是否把原文回填到输入框
  const sendMessage = useCallback(async (text: string) => {
    const trimmed = text.trim()
    const target = conversationRef.current
    if (!trimmed || !target || sendingRef.current) {
      return false
    }
    // 乐观更新：先把用户气泡插入消息流，接口返回后被服务端的真实消息替换
    const optimisticIndex = optimisticIndexRef.current--
    const optimisticMessage: ChatMessage = {
      conversation_id: target.id,
      index: optimisticIndex,
      type: 'human',
      content: trimmed,
      tool_calls: [],
      created_at: new Date().toISOString(),
      optimistic: true,
    }
    setMessages((prev) => [...prev, optimisticMessage])
    setSending(true)
    setError(null)
    try {
      const data = await chatApi.sendMessage(target.id, trimmed)
      // 用服务端返回的真实消息替换乐观气泡；按 index 合并时自然去重
      setMessages((prev) => mergeMessages(prev.filter((item) => !item.optimistic), data.chat_messages))
      setStatus(data.status)
      onMessagesChanged?.()
      return true
    } catch (e) {
      // 发送失败：撤回乐观气泡，返回 false 让输入框回填原文以便重试
      setMessages((prev) => prev.filter((item) => item.index !== optimisticIndex))
      setError(getErrorMessage(e))
      if (isStatusError(e)) {
        await loadHistory(target)
      }
      return false
    } finally {
      setSending(false)
    }
  }, [loadHistory, onMessagesChanged])

  // 处理工具确认（同意 / 拒绝）。
  // 后端 toolConfirm 只执行这一个工具并返回结果，不会自动继续对话；
  // 所以当该 AIMessage 上的所有工具都处理完后，前端需要再调一次 chat 接口（user_message 为 null）
  // 让 agent 拿到工具结果继续生成下一轮回复
  const confirmTool = useCallback(async (toolCallId: string, confirm: boolean) => {
    const target = conversationRef.current
    if (!target || sendingRef.current) {
      return
    }
    setConfirmingToolId(toolCallId)
    setError(null)
    try {
      const result = await chatApi.confirmTool(target.id, toolCallId, confirm)
      // 先用接口返回的结果更新本地对应工具卡片的状态和输出，避免再拉一次历史
      const nextMessages = messagesRef.current.map((message) => {
        if (message.type !== 'ai') {
          return message
        }
        return {
          ...message,
          tool_calls: message.tool_calls.map((call) => (
            call.id === toolCallId ? { ...call, status: result.status, tool_result: result.tool_result } : call
          )),
        }
      })
      setMessages(nextMessages)
      // 注意「拒绝」也算处理完成：否则会话会停在 pending 状态，且模型侧缺少这条 tool_call 的结果
      // 本条 AIMessage 上的全部工具都处理完（同意或拒绝）后，由前端再调一次 chat 接口继续对话
      if (!hasPendingToolCall(nextMessages)) {
        setStatus('active')
        // user_message 传 null：告诉后端这只是「带着工具结果继续」，不要新增用户消息
        const data = await chatApi.sendMessage(target.id, null)
        setMessages((prev) => mergeMessages(prev, data.chat_messages))
        setStatus(data.status)
        onMessagesChanged?.()
      }
    } catch (e) {
      setError(getErrorMessage(e))
      if (isStatusError(e)) {
        await loadHistory(target)
      }
    } finally {
      setConfirmingToolId(null)
    }
  }, [loadHistory, onMessagesChanged])

  const clearError = useCallback(() => setError(null), [])

  return {
    messages, status, loadingHistory, loadingMore, hasMoreHistory,
    sending, confirmingToolId, error,
    loadOlder, sendMessage, confirmTool, clearError,
  }
}
