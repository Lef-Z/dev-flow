// 应用根组件：组合侧边栏、消息区和输入框，并持有「当前选中会话」这一全局状态。
// 布局为左右两栏：左侧 Sidebar（可折叠），右侧 main（顶栏 + 消息流 + 输入框）。

import { useCallback, useEffect, useMemo, useState } from 'react'
import { Composer } from './components/Composer'
import { ConfirmDialog, NewConversationModal } from './components/Modal'
import { MessageList } from './components/MessageList'
import { Sidebar } from './components/Sidebar'
import { useConversation } from './hooks/useConversation'
import { useConversations } from './hooks/useConversations'
import { useTheme } from './hooks/useTheme'
import type { Conversation } from './types/chat'
import { formatFullTime, shortenWorkspace } from './utils/format'

const SIDEBAR_KEY = 'devflow.sidebar.collapsed'
const ACTIVE_KEY = 'devflow.active-conversation'

// 初始值直接从 localStorage / URL 读取，作为 useState 的初始值，避免首帧闪烁
function readCollapsed(): boolean {
  return window.localStorage.getItem(SIDEBAR_KEY) === '1'
}

// 优先使用 URL 上的 ?c=<id>（便于分享 / 刷新后恢复），其次取上次选中的会话
function readActiveId(): string | null {
  const fromUrl = new URLSearchParams(window.location.search).get('c')
  return fromUrl ?? window.localStorage.getItem(ACTIVE_KEY)
}

export default function App() {
  // 会话列表的增删改查（侧边栏数据源）
  const {
    conversations, loading, error: listError, refresh, createConversation, deleteConversation,
  } = useConversations()
  // 当前选中的会话 id；为 null 时显示空状态页
  const [activeId, setActiveId] = useState<string | null>(readActiveId)
  const [collapsed, setCollapsed] = useState<boolean>(readCollapsed)
  // 新建对话弹窗的状态
  const [showNewModal, setShowNewModal] = useState(false)
  const [modalError, setModalError] = useState<string | null>(null)
  const [creating, setCreating] = useState(false)
  // 待删除的会话（非 null 时显示确认弹窗）
  const [deleting, setDeleting] = useState<Conversation | null>(null)
  const [deletingBusy, setDeletingBusy] = useState(false)
  // 每次发送消息时递增，传给 MessageList 作为「强制回到底部」的信号
  const [scrollToken, setScrollToken] = useState(0)
  // 深浅色主题
  const { theme, toggleTheme } = useTheme()
  // 顶部轻提示（toast）的内容；非 null 时显示，定时自动消失。当前只用于压缩结果反馈
  const [toast, setToast] = useState<string | null>(null)

  // 从列表中找出当前会话对象；列表刷新后对象引用会变，但 id 不变，useConversation 内部按 id 判断是否重载
  const activeConversation = useMemo(
    () => conversations.find((item) => item.id === activeId) ?? null,
    [conversations, activeId],
  )

  // 列表加载完成后，若当前选中的会话已不存在（被删除或过期 id），则回到空状态
  useEffect(() => {
    if (!loading && activeId && conversations.length >= 0 && !conversations.some((item) => item.id === activeId)) {
      setActiveId(null)
    }
  }, [loading, conversations, activeId])

  // 消息变化后刷新列表：首条用户消息会把标题从「默认会话」改成消息内容，需要同步到侧边栏
  const handleMessagesChanged = useCallback(() => {
    void refresh()
  }, [refresh])

  // 当前会话的全部交互逻辑（历史、发送、工具确认）
  const {
    messages, status, loadingMore, hasMoreHistory,
    sending, streaming, streamingIndex, confirmingToolId, error: chatError,
    compacting,
    loadOlder, sendMessage, stopGeneration, confirmTool, compact, clearError,
  } = useConversation({ conversation: activeConversation, onMessagesChanged: handleMessagesChanged })

  // 侧边栏折叠状态持久化，刷新后保持
  useEffect(() => {
    window.localStorage.setItem(SIDEBAR_KEY, collapsed ? '1' : '0')
  }, [collapsed])

  // 把当前会话 id 同步到 URL（?c=...）和 localStorage，刷新 / 分享链接后能恢复
  useEffect(() => {
    const url = new URL(window.location.href)
    if (activeId) {
      window.localStorage.setItem(ACTIVE_KEY, activeId)
      url.searchParams.set('c', activeId)
    } else {
      window.localStorage.removeItem(ACTIVE_KEY)
      url.searchParams.delete('c')
    }
    window.history.replaceState(null, '', url)
  }, [activeId])

  // 新建对话：成功后自动选中新会话并关闭弹窗；失败时把错误显示在弹窗内
  const handleCreate = useCallback(async (workspace: string) => {
    setModalError(null)
    setCreating(true)
    try {
      const created = await createConversation(workspace.trim())
      setActiveId(created.conversation_id_str)
      setShowNewModal(false)
    } catch (e) {
      setModalError(e instanceof Error ? e.message : '创建对话失败')
    } finally {
      setCreating(false)
    }
  }, [createConversation])

  // 删除对话：软删除，成功后移出列表；删的是当前会话则回到空状态
  const handleDelete = useCallback(async () => {
    if (!deleting) {
      return
    }
    setDeletingBusy(true)
    try {
      await deleteConversation(deleting.id)
      if (deleting.id === activeId) {
        setActiveId(null)
      }
      setDeleting(null)
    } catch (e) {
      setModalError(e instanceof Error ? e.message : '删除对话失败')
      setDeleting(null)
    } finally {
      setDeletingBusy(false)
    }
  }, [activeId, deleteConversation, deleting])

  const handleToggleSidebar = useCallback(() => {
    setCollapsed((prev) => !prev)
  }, [])

  // 当前消息流里是否还有待确认的工具；有的话输入框要禁用并提示用户先处理
  const pendingTools = useMemo(
    () => messages.some((message) => message.type === 'ai' && message.tool_calls.some((call) => call.status === 'pending')),
    [messages],
  )

  const composerDisabled = !activeConversation || sending || streaming || pendingTools
  // 输入框占位文案按状态区分，给用户明确的下一步提示
  const composerPlaceholder = !activeConversation
    ? '请先选择或新建一个对话'
    : pendingTools
      ? '请先处理上方的工具确认请求'
      : '输入消息，Enter 发送，Shift+Enter 换行'

  const openNewModal = useCallback(() => {
    setModalError(null)
    setShowNewModal(true)
  }, [])

  // toast 显示 3 秒后自动消失。每次内容变化时重置定时器，避免连续两次提示时第一条被提前清掉
  useEffect(() => {
    if (!toast) {
      return
    }
    const timer = window.setTimeout(() => { setToast(null) }, 3000)
    return () => { window.clearTimeout(timer) }
  }, [toast])

  // 压缩当前会话上下文。成功与否都用 toast 反馈：
  // result 为 false 时后端没有执行压缩（如消息数过少），直接展示它给的 reason
  const handleCompact = useCallback(async () => {
    const result = await compact()
    if (!result) {
      return
    }
    setToast(result.result ? '上下文已压缩' : result.reason)
  }, [compact])

  return (
    <div className="app">
      {/* 左侧：会话列表侧边栏 */}
      <Sidebar
        conversations={conversations}
        activeId={activeId}
        collapsed={collapsed}
        loading={loading}
        error={listError}
        onSelect={(conversation) => { setActiveId(conversation.id) }}
        onNew={openNewModal}
        onDelete={(conversation) => setDeleting(conversation)}
        onToggle={handleToggleSidebar}
        onRetry={() => { void refresh() }}
      />

      {/* 右侧：顶栏 + 消息区 + 输入框 */}
      <main className="main">
        <header className="main-header">
          {/* 标题 + 工作目录（点击可复制完整路径） */}
          <div className="header-info">
            <h1 className="header-title">{activeConversation?.title ?? 'DevFlow'}</h1>
            {activeConversation && (
              <button
                className="header-workspace"
                title={`点击复制：${activeConversation.workspace}`}
                onClick={() => { void navigator.clipboard?.writeText(activeConversation.workspace) }}
              >
                {shortenWorkspace(activeConversation.workspace)}
              </button>
            )}
          </div>
          {/* 右侧状态区：待确认徽标、更新时间、压缩按钮、主题切换 */}
          <div className="header-actions">
            {status === 'pending' && <span className="badge pending">待确认</span>}
            {activeConversation && (
              <span className="header-time" title={formatFullTime(activeConversation.updated_at)}>
                更新于 {formatFullTime(activeConversation.updated_at)}
              </span>
            )}
            {/* 压缩只作用于当前会话；非 active（含历史未加载完）/ 发送中 / 流式输出中禁用，与后端的状态检查保持一致 */}
            {activeConversation && (
              <button
                className="button small compact-button"
                disabled={compacting || status !== 'active' || sending || streaming}
                onClick={() => { void handleCompact() }}
                title="把较早的消息压缩成摘要，缩短模型看到的上下文（不影响聊天记录）"
              >
                {compacting ? '压缩中…' : '压缩上下文'}
              </button>
            )}
            <button
              className="icon-button"
              onClick={toggleTheme}
              title={theme === 'dark' ? '切换到浅色主题' : '切换到深色主题'}
              aria-label={theme === 'dark' ? '切换到浅色主题' : '切换到深色主题'}
            >
              {theme === 'dark' ? '☀' : '☾'}
            </button>
          </div>
        </header>

        {/* 轻提示：悬浮在顶栏下方，3 秒后自动消失 */}
        {toast && <div className="toast" role="status">{toast}</div>}

        {/* 接口错误横幅：chatError 是当前会话操作的错误，listError 是列表加载的错误 */}
        {(chatError || listError) && (
          <div className="error-banner" role="alert">
            <span>{chatError ?? listError}</span>
            <button className="link-button" onClick={() => { clearError(); void refresh() }}>
              {chatError ? '关闭' : '重试'}
            </button>
          </div>
        )}

        {activeConversation ? (
          <>
            <MessageList
              messages={messages}
              sending={sending}
              confirmingToolId={confirmingToolId}
              hasMoreHistory={hasMoreHistory}
              loadingMore={loadingMore}
              streamingIndex={streamingIndex}
              // 每次发送前递增 scrollToken，通知 MessageList 强制回到底部
              scrollToken={scrollToken}
              onLoadOlder={() => { void loadOlder() }}
              onStop={stopGeneration}
              onConfirmTool={(toolCallId, confirm) => { void confirmTool(toolCallId, confirm) }}
            />
            <Composer
              disabled={composerDisabled}
              busy={sending || streaming}
              placeholder={composerPlaceholder}
              // 发送失败时 sendMessage 返回 false，Composer 会把原文回填到输入框
              onSend={async (text) => {
                setScrollToken((token) => token + 1)
                return sendMessage(text)
              }}
            />
          </>
        ) : (
          /* 未选中会话时的空状态页 */
          <div className="empty-state">
            <h2>开始一个新对话</h2>
            <p>选择工作目录后创建对话，agent 会在该目录内读写文件、执行命令。</p>
            <button className="button primary" onClick={openNewModal}>新建对话</button>
          </div>
        )}
      </main>

      {/* 新建对话弹窗：输入工作目录绝对路径 */}
      {showNewModal && (
        <NewConversationModal
          loading={creating}
          error={modalError}
          onSubmit={(workspace) => { void handleCreate(workspace) }}
          onClose={() => { setShowNewModal(false); setModalError(null) }}
        />
      )}

      {/* 删除确认弹窗 */}
      {deleting && (
        <ConfirmDialog
          title="删除对话"
          description={`确定删除「${deleting.title}」吗？对话记录将被标记为已删除，无法在列表中恢复。`}
          confirmText="删除"
          danger
          onConfirm={() => { void handleDelete() }}
          onClose={() => { if (!deletingBusy) setDeleting(null) }}
        />
      )}
    </div>
  )
}
