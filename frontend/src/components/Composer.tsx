// 底部输入框：Enter 发送、Shift+Enter 换行、自动增高；发送失败时回填原文。

import { useRef, useState, type KeyboardEvent } from 'react'

interface ComposerProps {
  // 禁用输入：未选中会话、正在发送、或有工具待确认时
  disabled: boolean
  // 正在等待接口返回
  busy: boolean
  placeholder: string
  // 返回 false 表示发送失败，此时原文会回填到输入框
  onSend: (text: string) => Promise<boolean>
}

export function Composer({ disabled, busy, placeholder, onSend }: ComposerProps) {
  const [value, setValue] = useState('')
  // 需要操作真实 DOM 来调整高度，所以用 ref
  const textareaRef = useRef<HTMLTextAreaElement>(null)

  // 自动增高：先重置为 auto 让 scrollHeight 回到内容实际高度，再设置（上限 200px）
  const resize = () => {
    const textarea = textareaRef.current
    if (!textarea) {
      return
    }
    textarea.style.height = 'auto'
    textarea.style.height = `${Math.min(textarea.scrollHeight, 200)}px`
  }

  const submit = async () => {
    const text = value.trim()
    // 空内容、已禁用、正在发送时不重复提交
    if (!text || disabled || busy) {
      return
    }
    // 先清空输入框再发请求，给用户「已发送」的即时反馈
    setValue('')
    const sent = await onSend(text)
    // 发送失败时把原文回填到输入框，方便用户直接重试
    if (!sent) {
      setValue(text)
    }
    resize()
  }

  const handleKeyDown = (event: KeyboardEvent<HTMLTextAreaElement>) => {
    // isComposing 用来避开中文输入法按 Enter 确认候选词的情况
    if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent.isComposing) {
      event.preventDefault()
      void submit()
    }
  }

  return (
    <div className="composer">
      <textarea
        ref={textareaRef}
        className="composer-input"
        value={value}
        placeholder={placeholder}
        disabled={disabled}
        rows={1}
        onChange={(event) => { setValue(event.target.value); resize() }}
        onKeyDown={handleKeyDown}
      />
      <button className="send-button" onClick={() => void submit()} disabled={disabled || busy || !value.trim()}>
        {busy ? '处理中…' : '发送'}
      </button>
    </div>
  )
}
