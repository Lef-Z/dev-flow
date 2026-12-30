// 单个会话的全部交互逻辑：历史加载 / 向上翻页 / 发送消息 / 工具确认 / 停止生成。
// 发送消息走流式接口（/chat/stream），前端根据事件逐步更新消息列表，形成打字机效果。

import { useCallback, useEffect, useRef, useState } from 'react'
import { chatApi } from '../api/chat'
import { getErrorMessage, isStatusError } from './useConversations'
import type {
  ChatMessage, ChatStreamEvent, CompactResponse, Conversation, ConversationStatus,
} from '../types/chat'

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
  // 是否正在接收流式响应。与 sending 分开：工具确认后继续对话时 sending 为 false，但流仍在进行
  streaming: boolean
  // 当前正在流式输出的 AI 消息 index，MessageList 据此决定哪条消息需要打字机渲染
  streamingIndex: number | null
  // 停止当前正在进行的流式生成
  stopGeneration: () => void
  // 正在确认中的工具 id，用于禁用同一张卡片上的按钮并显示「执行中…」
  confirmingToolId: string | null
  // 压缩请求进行中，顶栏按钮据此禁用并切换文案
  compacting: boolean
  error: string | null
  loadOlder: () => Promise<void>
  sendMessage: (text: string) => Promise<boolean>
  confirmTool: (toolCallId: string, confirm: boolean) => Promise<void>
  // 压缩当前会话上下文，返回是否执行了压缩以及后端给的原因（供调用方展示提示）
  compact: () => Promise<CompactResponse | null>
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
  // 正在流式接收的 AI 消息序号；null 表示当前没有进行中的流
  const [streamingIndex, setStreamingIndex] = useState<number | null>(null)
  const [confirmingToolId, setConfirmingToolId] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  // 压缩请求进行中：按钮据此禁用并显示「压缩中…」
  const [compacting, setCompacting] = useState(false)

  // ---- ref 镜像：给异步回调读取「最新值」，且修改不会触发渲染 ----
  // 回调里如果直接依赖 state，闭包会捕获旧值；用 ref 可以在 useCallback 依赖不变的情况下读到最新状态
  const conversationRef = useRef(conversation)
  conversationRef.current = conversation
  // 乐观气泡使用负数 index，避免和后端真实消息的正数 index 冲突
  const optimisticIndexRef = useRef(-1)
  const sendingRef = useRef(sending)
  sendingRef.current = sending
  // 取消当前流式请求的控制器。用户点击「停止生成」或切换会话时调用 abort()
  const abortRef = useRef<AbortController | null>(null)
  const messagesRef = useRef(messages)
  messagesRef.current = messages

  // 加载会话尾部历史。history 接口的 offset 是「绝对消息 index」而非页码，
  // 窗口为 [offset, offset + limit - 1]，所以要先用 message_count 算出尾部窗口的起点
  // forceTail：忽略 message_count，直接从 0 开始拉取。
  // 用于中断后的恢复：此时数据库可能已经回滚，侧边栏里的 message_count 是旧值，
  // 按它计算偏移量可能漏掉消息，所以改为从头发起，由 limit 保证只取尾部
  const loadHistory = useCallback(async (target: Conversation, forceTail = false) => {
    setLoadingHistory(true)
    setError(null)
    try {
      // 历史接口的 offset 是绝对消息 index；首屏需要拿到尾部，所以从 message_count - limit 开始
      const offset = forceTail ? 0 : Math.max(0, target.message_count - HISTORY_LIMIT)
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

  // 把一个流式事件应用到本地消息列表。
  // 所有用 setMessages 的地方都返回全新数组，方便 React 按引用判断是否需要重渲染
  const applyStreamEvent = useCallback((event: ChatStreamEvent) => {
    switch (event.type) {
      case 'user_message': {
        // 用服务端返回的真实消息替换本地乐观气泡，保证 index 与数据库一致
        const realMessage: ChatMessage = {
          conversation_id: null,
          index: event.index,
          type: 'human',
          content: event.content,
          tool_calls: [],
          created_at: event.created_at,
        }
        setMessages((prev) => mergeMessages(prev.filter((item) => !item.optimistic), [realMessage]))
        break
      }
      case 'message_start': {
        // 新的 AI 消息开始：插入一条空气泡，后续的 content_delta 会填充它
        const emptyAi: ChatMessage = {
          conversation_id: null,
          index: event.index,
          type: 'ai',
          content: '',
          tool_calls: [],
          created_at: event.created_at,
        }
        setMessages((prev) => mergeMessages(prev, [emptyAi]))
        setStreamingIndex(event.index)
        break
      }
      case 'content_delta': {
        // 文字片段追加到对应消息。实际渲染交给打字机 hook 平滑处理，这里只更新数据源
        setMessages((prev) => prev.map((message) => (
          message.index === event.index
            ? { ...message, content: (message.content ?? '') + event.delta }
            : message
        )))
        break
      }
      case 'message_end': {
        // 流结束：用服务端的最终文本覆盖本地累积值，纠正打字机动画期间可能的偏差
        setMessages((prev) => prev.map((message) => (
          message.index === event.index ? { ...message, content: event.content } : message
        )))
        // 同时结束这条消息的打字机状态：否则 message_end 的完整文本会被当作新片段重新播放
        setStreamingIndex((prev) => (prev === event.index ? null : prev))
        break
      }
      case 'tool_call': {
        // 工具调用卡片出现，状态为「执行中」；随后 tool_result 会更新它的状态和输出
        setMessages((prev) => prev.map((message) => (
          message.index === event.index
            ? { ...message, tool_calls: [...message.tool_calls, event.tool_call] }
            : message
        )))
        break
      }
      case 'tool_result': {
        // 更新对应工具卡片。pending 表示需要用户确认，success / error 表示已经执行完毕
        setMessages((prev) => prev.map((message) => {
          if (message.index !== event.index) {
            return message
          }
          return {
            ...message,
            tool_calls: message.tool_calls.map((call) => (
              call.id === event.tool_call.id
                ? { ...call, status: event.tool_call.status, tool_result: event.tool_call.tool_result }
                : call
            )),
          }
        }))
        // 待确认状态立即生效，让输入框尽早禁用，避免用户在 pending 期间继续发消息
        if (event.tool_call.status === 'pending') {
          setStatus('pending')
        }
        break
      }
      case 'done': {
        // 本轮结束：同步会话状态。pending 意味着有工具等待确认，输入框应保持禁用
        setStatus(event.status)
        break
      }
    }
  }, [])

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
    // 每次发送创建独立的取消控制器，停止生成或切换会话时中止请求
    const controller = new AbortController()
    abortRef.current = controller
    // 乐观气泡是否已被服务端的真实消息替换。停止生成时据此判断是否需要撤回乐观气泡
    let optimisticReplaced = false
    try {
      // 流式发送：事件由 applyStreamEvent 逐个应用到消息列表
      await chatApi.streamMessage(target.id, trimmed, (event) => {
        if (event.type === 'user_message') {
          optimisticReplaced = true
        }
        applyStreamEvent(event)
      }, controller.signal)
      onMessagesChanged?.()
      return true
    } catch (e) {
      // 用户主动停止：不视为错误
      if (controller.signal.aborted) {
        // 后端的回滚范围取决于中断位置：可能整轮回滚（包括用户消息），
        // 也可能保留已提交的工具轮次。前端无法准确推断，所以以数据库为准重新加载，
        // 避免界面显示的内容和数据库不一致（刷新后消失会让用户困惑）
        await loadHistory(target, true)
        // 用户消息未落库时返回 false，让输入框回填原文方便重新发送
        return optimisticReplaced
      }
      // 发送失败：撤回乐观气泡，返回 false 让输入框回填原文以便重试
      setMessages((prev) => prev.filter((item) => item.index !== optimisticIndex))
      setError(getErrorMessage(e))
      if (isStatusError(e)) {
        await loadHistory(target)
      }
      return false
    } finally {
      abortRef.current = null
      setStreamingIndex(null)
      setSending(false)
    }
  }, [applyStreamEvent, loadHistory, onMessagesChanged])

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
        // user_message 传 null：告诉后端这只是「带着工具结果继续」，不要新增用户消息。
        // 这里同样走流式接口，保证工具确认后的回复也有打字机效果
        const controller = new AbortController()
        abortRef.current = controller
        try {
          await chatApi.streamMessage(target.id, null, applyStreamEvent, controller.signal)
        } finally {
          abortRef.current = null
          setStreamingIndex(null)
        }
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
  }, [applyStreamEvent, loadHistory, onMessagesChanged])

  // 停止当前流式生成：中止 fetch 请求。后端会保留已经完整落库的消息，只丢弃正在流式输出的那一条
  const stopGeneration = useCallback(() => {
    abortRef.current?.abort()
  }, [])

  // 手动压缩当前会话的上下文。
  // 返回 CompactResponse 让调用方决定提示文案；接口报错（如会话非 active）时写入 error 并返回 null
  const compact = useCallback(async (): Promise<CompactResponse | null> => {
    const target = conversationRef.current
    // 发送中 / 流式输出中不允许压缩：后端会拒绝非 active 状态，前端提前拦住避免无效请求
    if (!target || sendingRef.current) {
      return null
    }
    setCompacting(true)
    setError(null)
    try {
      return await chatApi.compactConversation(target.id)
    } catch (e) {
      setError(getErrorMessage(e))
      return null
    } finally {
      setCompacting(false)
    }
  }, [])

  // 切换会话或组件卸载时，中止进行中的流，避免旧会话的事件写进新会话的消息列表
  useEffect(() => () => {
    abortRef.current?.abort()
  }, [conversation?.id])

  const clearError = useCallback(() => setError(null), [])

  return {
    messages, status, loadingHistory, loadingMore, hasMoreHistory,
    // streaming 由 streamingIndex 推导：只要有一条 AI 消息正在输出，就视为流式进行中
    sending, streaming: streamingIndex !== null, streamingIndex, confirmingToolId, compacting, error,
    loadOlder, sendMessage, stopGeneration, confirmTool, compact, clearError,
  }
}
