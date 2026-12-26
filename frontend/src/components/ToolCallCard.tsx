// 工具调用卡片：展示 agent 发起的一次工具调用（名称、参数、执行结果）。
// 需要用户确认的工具（非 read/grep/glob）会显示「同意执行 / 拒绝执行」按钮。

import { useState } from 'react'
import type { ToolCall } from '../types/chat'
import { formatJson } from '../utils/format'

interface ToolCallCardProps {
  toolCall: ToolCall
  // 有请求在进行时禁用按钮，避免重复提交
  disabled: boolean
  // 当前卡片是否正在确认中（显示「执行中…」）
  confirming: boolean
  onConfirm: (toolCallId: string, confirm: boolean) => void
}

// 状态徽标文案，与后端 ToolCallSchema.status 对应
const STATUS_LABEL: Record<ToolCall['status'], string> = {
  running: '执行中',
  pending: '待确认',
  interrupted: '已中断',
  success: '成功',
  error: '失败',
}

export function ToolCallCard({ toolCall, disabled, confirming, onConfirm }: ToolCallCardProps) {
  // 待确认的卡片默认展开，让用户一眼看到要执行什么；已完成的默认折叠
  const [expanded, setExpanded] = useState(toolCall.status === 'pending')
  // bash 工具的 command 参数单独提到顶部醒目展示，其余参数放进「参数」折叠区
  const command = typeof toolCall.args.command === 'string' ? toolCall.args.command : null
  const otherArgs = command !== null
    ? Object.fromEntries(Object.entries(toolCall.args).filter(([key]) => key !== 'command'))
    : toolCall.args

  return (
    <div className={toolCall.status === 'pending' ? 'tool-card pending' : 'tool-card'}>
      {/* 点击头部整行切换展开 / 折叠 */}
      <div className="tool-card-header" onClick={() => setExpanded((prev) => !prev)}>
        <span className="tool-icon">🔧</span>
        <span className="tool-name">{toolCall.name}</span>
        <span className={`badge ${toolCall.status}`}>{STATUS_LABEL[toolCall.status]}</span>
        <span className="tool-expand">{expanded ? '▾' : '▸'}</span>
      </div>

      {expanded && (
        <div className="tool-card-body">
          {command !== null && <pre className="tool-command">{command}</pre>}
          {Object.keys(otherArgs).length > 0 && (
            <details className="tool-args" open={Object.keys(otherArgs).length <= 3}>
              <summary>参数</summary>
              <pre>{formatJson(otherArgs)}</pre>
            </details>
          )}
          {toolCall.tool_result !== null && (
            <details className="tool-result">
              <summary>执行结果</summary>
              <pre>{toolCall.tool_result}</pre>
            </details>
          )}
        </div>
      )}

      {/* 只有 pending 状态才显示操作按钮；成功 / 失败的只展示结果 */}
      {toolCall.status === 'pending' && (
        <div className="tool-actions">
          <button
            className="button primary small"
            disabled={disabled || confirming}
            onClick={() => onConfirm(toolCall.id, true)}
          >
            {confirming ? '执行中…' : '同意执行'}
          </button>
          <button
            className="button danger small"
            disabled={disabled || confirming}
            onClick={() => onConfirm(toolCall.id, false)}
          >
            拒绝执行
          </button>
        </div>
      )}
    </div>
  )
}
