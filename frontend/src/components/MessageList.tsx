// 消息流组件：渲染用户气泡、AI 回复（Markdown）和工具卡片，并负责滚动行为。
//
// 滚动策略：
// - 用户停在底部附近时，新消息自动跟随滚动
// - 用户向上翻看历史时，新消息不打扰，只在底部显示「有新消息」按钮
// - 用户自己发送消息时，无条件回到底部
// 关键点：不能用 scroll 事件推断用户意图，因为程序触发的平滑滚动也会连续触发 scroll 事件

import { useCallback, useEffect, useRef, useState } from 'react'
import ReactMarkdown from 'react-markdown'
import remarkGfm from 'remark-gfm'
import { useTypewriter } from '../hooks/useTypewriter'
import type { ChatMessage } from '../types/chat'
import { ToolCallCard } from './ToolCallCard'

interface MessageListProps {
  messages: ChatMessage[]
  sending: boolean
  confirmingToolId: string | null
  hasMoreHistory: boolean
  loadingMore: boolean
  // 正在流式输出的 AI 消息 index；null 表示当前没有流式输出
  streamingIndex: number | null
  // 停止生成按钮的回调
  onStop: () => void
  // 每次用户发送消息时递增，强制消息区回到底部
  scrollToken: number
  onLoadOlder: () => void
  onConfirmTool: (toolCallId: string, confirm: boolean) => void
}

// 单条 AI 消息的正文渲染。
// 正在流式输出的消息由 useTypewriter 平滑显示；历史消息直接渲染完整文本，不做动画
function AiMessageContent({ message, streaming }: { message: ChatMessage; streaming: boolean }) {
  const { visibleText, push, finish } = useTypewriter()
  // 记录上一次推入队列的位置，保证每个片段只入队一次
  const pushedLengthRef = useRef(0)

  useEffect(() => {
    const content = message.content ?? ''
    if (streaming) {
      // 只把新增的部分推入打字机队列，已经显示过的内容不重复处理
      if (content.length > pushedLengthRef.current) {
        push(content.slice(pushedLengthRef.current))
        pushedLengthRef.current = content.length
      }
    } else {
      // 流结束：立即显示全部剩余内容
      finish()
    }
  }, [message.content, streaming, push, finish])

  // 非流式消息直接显示完整内容；流式消息显示打字机已经吐出的部分
  const text = streaming ? visibleText : (message.content ?? '')
  if (!text) {
    return null
  }
  return (
    <div className="markdown-body">
      <ReactMarkdown remarkPlugins={[remarkGfm]}>{text}</ReactMarkdown>
    </div>
  )
}

export function MessageList(props: MessageListProps) {
  const { messages, sending, streamingIndex, confirmingToolId, scrollToken } = props
  // 滚动容器，scrollTo 的目标
  const containerRef = useRef<HTMLDivElement>(null)
  // 内层内容容器，ResizeObserver 监听它的高度变化
  const contentRef = useRef<HTMLDivElement>(null)
  // 列表末尾的锚点，目前仅用于保证容器内容撑开，保留以便将来扩展
  const bottomRef = useRef<HTMLDivElement>(null)
  // 上一次渲染时最后一条消息的标识，用来判断是否发生了「尾部追加」
  const lastMessageKeyRef = useRef('')
  // 用户是否停留在底部附近：只有此时才自动跟随新消息，向上翻看历史时不打扰
  const pinnedRef = useRef(true)
  // 是否显示「有新消息」悬浮按钮
  const [showJumpButton, setShowJumpButton] = useState(false)

  // 最后一条消息是否有正在自动执行的工具。执行期间用它抑制「正在输入」动画，
  // 因为此时工具卡片自己会显示「执行中」状态。
  // 注意只看 running 而不看 pending：等待用户确认时保留动画，给用户「正在等待」的提示
  const lastMessage = messages.length > 0 ? messages[messages.length - 1] : null
  const lastMessageHasRunningTool = !!lastMessage
    && lastMessage.type === 'ai'
    && lastMessage.tool_calls.some((call) => call.status === 'running')

  // 距底部小于 80px 视为「停在底部」，给一点容差避免精确相等判断失效
  const isNearBottom = useCallback(() => {
    const container = containerRef.current
    if (!container) {
      return true
    }
    return container.scrollHeight - container.scrollTop - container.clientHeight < 80
  }, [])

  // 仅由用户主动滚动（滚轮 / 触摸 / 键盘 / 拖拽滚动条）更新「是否停在底部」；
  // 程序触发的平滑滚动会连续触发 scroll 事件，若据此判断会在动画途中误判为「用户在浏览历史」
  const updateUserScrollState = useCallback(() => {
    const nearBottom = isNearBottom()
    pinnedRef.current = nearBottom
    if (nearBottom) {
      setShowJumpButton(false)
    }
  }, [isNearBottom])

  const scrollToBottom = useCallback((behavior: ScrollBehavior) => {
    containerRef.current?.scrollTo({ top: containerRef.current.scrollHeight, behavior })
  }, [])

  // 滚轮向上：用户明确想离开底部，立即取消跟随（不等 scroll 事件，否则动画期间会误判）
  // 滚轮向下且已经接近底部：恢复跟随并隐藏「有新消息」按钮
  const handleWheel = useCallback((event: React.WheelEvent) => {
    if (event.deltaY < 0) {
      pinnedRef.current = false
    } else if (isNearBottom()) {
      pinnedRef.current = true
      setShowJumpButton(false)
    }
  }, [isNearBottom])

  // 触摸滑动结束后按实际位置判定（滑动过程中无法预判方向）
  const handleTouchEnd = useCallback(() => {
    updateUserScrollState()
  }, [updateUserScrollState])

  // 键盘滚动（方向键 / PageUp / PageDown / Home / End / 空格）后按位置判定
  const handleKeyDown = useCallback((event: React.KeyboardEvent) => {
    const scrollKeys = ['ArrowUp', 'ArrowDown', 'PageUp', 'PageDown', 'Home', 'End', ' ', 'Spacebar']
    if (scrollKeys.includes(event.key)) {
      requestAnimationFrame(updateUserScrollState)
    }
  }, [updateUserScrollState])

  // 用户发送新消息时由父组件递增 scrollToken：无条件视为「停在底部」，保证回拉。
  // 必须声明在下方 messages effect 之前：同一渲染内 effect 按声明顺序执行，这样能先生效
  useEffect(() => {
    if (scrollToken > 0) {
      pinnedRef.current = true
    }
  }, [scrollToken])

  useEffect(() => {
    const last = messages.length > 0 ? messages[messages.length - 1] : null
    // 标识包含 index、类型和是否乐观占位：服务端消息替换乐观气泡时 index 会从负数变成正数，
    // 这样也能被识别为「尾部追加」，从而触发跟随滚动
    const lastKey = last ? `${last.index}:${last.type}:${last.optimistic ? 'opt' : ''}` : ''
    // 只有最后一条消息变化（尾部追加）时才需要考虑跟随滚动；向上翻页是向前插入，最后一条不变
    if (last && lastKey !== lastMessageKeyRef.current) {
      if (pinnedRef.current) {
        // 等浏览器完成本次渲染的布局后再滚动，否则乐观气泡尚未撑开容器高度
        const frame = requestAnimationFrame(() => {
          scrollToBottom('smooth')
          setShowJumpButton(false)
        })
        lastMessageKeyRef.current = lastKey
        return () => cancelAnimationFrame(frame)
      }
      // 用户正在浏览历史：不打扰，只显示「有新消息」提示
      setShowJumpButton(true)
    }
    lastMessageKeyRef.current = lastKey
  }, [messages, scrollToBottom])

  // 首次加载会话历史时直接定位到底部（不用平滑动画，避免从顶部一路滚下来）
  // 这个 effect 只在组件挂载时执行一次（scrollToBottom 引用稳定）
  useEffect(() => {
    const frame = requestAnimationFrame(() => {
      scrollToBottom('auto')
      pinnedRef.current = true
    })
    return () => cancelAnimationFrame(frame)
  }, [scrollToBottom])

  // 打字机输出期间，最后一条消息的 index 不变，但内容高度会持续增长。
  // 用 ResizeObserver 监听内容高度变化，配合 pinnedRef 实现「停在底部时自动跟随」
  useEffect(() => {
    const content = contentRef.current
    if (!content || typeof ResizeObserver === 'undefined') {
      return
    }
    const observer = new ResizeObserver(() => {
      // 只有用户仍停在底部时才跟随；向上翻看历史时不打扰
      if (pinnedRef.current) {
        scrollToBottom('auto')
      } else if (streamingIndex !== null) {
        setShowJumpButton(true)
      }
    })
    observer.observe(content)
    return () => observer.disconnect()
  }, [scrollToBottom, streamingIndex])

  return (
    // 外层 wrap 是 relative 容器，用来承载绝对定位的「有新消息」按钮；内层才是真正的滚动容器
    <div className="message-list-wrap">
      <div
        className="message-list"
        ref={containerRef}
        onWheel={handleWheel}
        onTouchEnd={handleTouchEnd}
        onKeyDown={handleKeyDown}
      >
      {/* 内层容器把所有消息包在一起，ResizeObserver 监听它的高度变化来实现打字机期间的自动跟随 */}
      <div ref={contentRef}>
      {props.hasMoreHistory && (
        <div className="load-older">
          <button className="link-button" onClick={props.onLoadOlder} disabled={props.loadingMore}>
            {props.loadingMore ? '加载中…' : '加载更早的消息'}
          </button>
        </div>
      )}
      {messages.map((message) => {
        // 后端已把 ToolMessage 合并进所属 AIMessage 的 tool_calls，所以这里只有 human / ai 两种消息
        if (message.type === 'human') {
          return (
            <div className="message-row human" key={`human-${message.index}`}>
              <div className="message-bubble human">{message.content}</div>
            </div>
          )
        }
        return (
          <div className="message-row ai" key={`ai-${message.index}`}>
            <div className="message-avatar">AI</div>
            <div className="message-content">
              <AiMessageContent message={message} streaming={message.index === streamingIndex} />
              {message.tool_calls.map((toolCall) => (
                <ToolCallCard
                  key={toolCall.id || `${message.index}-${toolCall.name}`}
                  toolCall={toolCall}
                  disabled={sending || confirmingToolId !== null}
                  confirming={confirmingToolId === toolCall.id}
                  onConfirm={props.onConfirmTool}
                />
              ))}
              {/* 该轮被用户中断：工具没有留下结果，明确告知用户这一轮没有正常完成 */}
              {message.tool_calls.some((call) => call.status === 'interrupted') && (
                <div className="interrupted-notice">生成已中断</div>
              )}
            </div>
          </div>
        )
      })}
      {/* 发送中但还没有任何文字到达时显示「正在输入」动画；一旦有文字就开始打字机渲染。
          工具自动执行期间（最后一条消息有 running 工具）不显示，避免与工具卡片的「执行中」状态重复 */}
      {sending && streamingIndex === null && !lastMessageHasRunningTool && (
        <div className="message-row ai">
          <div className="message-avatar">AI</div>
          <div className="typing-indicator"><span></span><span></span><span></span></div>
        </div>
      )}
      <div ref={bottomRef} />
      </div>
      </div>
      {/* 流式输出期间显示「停止生成」，点击后中止请求并保留已生成的内容 */}
      {streamingIndex !== null && (
        <button className="stop-generation" onClick={props.onStop}>
          ■ 停止生成
        </button>
      )}
      {showJumpButton && (
        <button className="jump-to-latest" onClick={() => { scrollToBottom('smooth'); setShowJumpButton(false) }}>
          ↓ 有新消息
        </button>
      )}
    </div>
  )
}
