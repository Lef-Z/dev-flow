// 左侧会话列表侧边栏：新建入口、会话列表、折叠态。
// 折叠后只保留一个窄条，显示「展开」和「新建」两个图标按钮。

import type { Conversation } from '../types/chat'
import { formatRelativeTime, shortenWorkspace } from '../utils/format'

interface SidebarProps {
  conversations: Conversation[]
  activeId: string | null
  collapsed: boolean
  loading: boolean
  error: string | null
  onSelect: (conversation: Conversation) => void
  onNew: () => void
  onDelete: (conversation: Conversation) => void
  onToggle: () => void
  onRetry: () => void
}

export function Sidebar(props: SidebarProps) {
  const { conversations, activeId, collapsed, loading, error } = props

  // 折叠态：窄条 + 两个图标按钮
  if (collapsed) {
    return (
      <aside className="sidebar collapsed">
        <div className="sidebar-collapsed-actions">
          <button className="icon-button" onClick={props.onToggle} aria-label="展开侧边栏" title="展开侧边栏">☰</button>
          <button className="icon-button" onClick={props.onNew} aria-label="新建对话" title="新建对话">＋</button>
        </div>
      </aside>
    )
  }

  return (
    <aside className="sidebar">
      <div className="sidebar-header">
        <span className="brand">DevFlow</span>
        <button className="icon-button" onClick={props.onToggle} aria-label="收起侧边栏" title="收起侧边栏">☰</button>
      </div>
      <button className="new-chat-button" onClick={props.onNew}>＋ 新建对话</button>

      <div className="conversation-list">
        {/* 列表状态：加载中 / 加载失败可重试 / 空列表提示 */}
        {loading && <p className="sidebar-hint">加载中…</p>}
        {!loading && error && (
          <div className="sidebar-error">
            <p>{error}</p>
            <button className="link-button" onClick={props.onRetry}>重试</button>
          </div>
        )}
        {!loading && !error && conversations.length === 0 && (
          <p className="sidebar-hint">还没有对话，点击上方按钮新建一个。</p>
        )}
        {conversations.map((conversation) => {
          const active = conversation.id === activeId
          return (
            // 整行可点击选中；用 role=button + tabIndex 支持键盘操作
            <div
              key={conversation.id}
              className={active ? 'conversation-item active' : 'conversation-item'}
              onClick={() => props.onSelect(conversation)}
              role="button"
              tabIndex={0}
              onKeyDown={(event) => { if (event.key === 'Enter') props.onSelect(conversation) }}
            >
              <div className="conversation-main">
                <div className="conversation-title-row">
                  <span className="conversation-title">{conversation.title || '未命名对话'}</span>
                  {/* 有工具等待确认时显示徽标，提示用户回去处理 */}
                  {conversation.status === 'pending' && <span className="badge pending">待确认</span>}
                </div>
                <div className="conversation-meta">
                  <span className="conversation-workspace" title={conversation.workspace}>{shortenWorkspace(conversation.workspace)}</span>
                  <span>{formatRelativeTime(conversation.updated_at)}</span>
                </div>
              </div>
              {/* 删除按钮：悬停时显示；stopPropagation 避免触发整行的选中 */}
              <button
                className="conversation-delete"
                aria-label="删除对话"
                title="删除对话"
                onClick={(event) => { event.stopPropagation(); props.onDelete(conversation) }}
              >
                ×
              </button>
            </div>
          )
        })}
      </div>
    </aside>
  )
}
