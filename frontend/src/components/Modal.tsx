// 通用弹窗组件：Modal 负责遮罩、Esc 关闭、点击遮罩关闭；
// ConfirmDialog 是带「取消 / 确认」的二次确认弹窗；NewConversationModal 是新建对话表单。

import { useEffect, useState, type FormEvent, type ReactNode } from 'react'

interface ModalProps {
  title: string
  onClose: () => void
  children: ReactNode
  // 底部按钮区，由调用方传入
  footer?: ReactNode
  width?: number
}

export function Modal({ title, onClose, children, footer, width = 480 }: ModalProps) {
  // 监听 Esc 关闭；onClose 变化时重新绑定
  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        onClose()
      }
    }
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [onClose])

  return (
    // onMouseDown 判断事件目标是遮罩本身时才关闭，避免点击弹窗内部误关
    <div className="modal-overlay" onMouseDown={(event) => { if (event.target === event.currentTarget) onClose() }}>
      <div className="modal" style={{ width }} role="dialog" aria-modal="true" aria-label={title}>
        <div className="modal-header">
          <h2>{title}</h2>
          <button className="icon-button" onClick={onClose} aria-label="关闭">×</button>
        </div>
        <div className="modal-body">{children}</div>
        {footer && <div className="modal-footer">{footer}</div>}
      </div>
    </div>
  )
}

interface ConfirmDialogProps {
  title: string
  description: string
  confirmText?: string
  danger?: boolean
  onConfirm: () => void
  onClose: () => void
}

export function ConfirmDialog({ title, description, confirmText = '确认', danger, onConfirm, onClose }: ConfirmDialogProps) {
  // danger 为 true 时确认按钮显示为红色（如删除操作）
  return (
    <Modal
      title={title}
      onClose={onClose}
      width={420}
      footer={(
        <>
          <button className="button" onClick={onClose}>取消</button>
          <button className={danger ? 'button danger' : 'button primary'} onClick={onConfirm}>{confirmText}</button>
        </>
      )}
    >
      <p className="confirm-description">{description}</p>
    </Modal>
  )
}

interface NewConversationModalProps {
  loading: boolean
  error: string | null
  onSubmit: (workspace: string) => void
  onClose: () => void
}

export function NewConversationModal({ loading, error, onSubmit, onClose }: NewConversationModalProps) {
  // 受控输入：工作目录绝对路径
  const [workspace, setWorkspace] = useState('')

  // 支持在输入框按 Enter 提交表单
  const handleSubmit = (event: FormEvent) => {
    event.preventDefault()
    onSubmit(workspace)
  }

  return (
    <Modal
      title="新建对话"
      onClose={onClose}
      footer={(
        <>
          <button className="button" onClick={onClose} disabled={loading}>取消</button>
          <button className="button primary" onClick={() => onSubmit(workspace)} disabled={loading || !workspace.trim()}>
            {loading ? '创建中…' : '创建'}
          </button>
        </>
      )}
    >
      <form onSubmit={handleSubmit}>
        <label className="field-label" htmlFor="workspace-input">工作目录（绝对路径）</label>
        <input
          id="workspace-input"
          className="text-input"
          value={workspace}
          onChange={(event) => setWorkspace(event.target.value)}
          placeholder="例如 C:\Users\10694\code\dev-flow 或 ~/code/dev-flow"
          autoFocus
        />
        <p className="field-hint">agent 的文件读写和命令执行都会被限制在该目录内，必须是已存在的目录。</p>
        {error && <p className="form-error">{error}</p>}
      </form>
    </Modal>
  )
}
