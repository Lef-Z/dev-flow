// 会话列表的数据层：负责拉取列表、新建会话、删除会话。
// 侧边栏直接消费这里返回的 conversations，App 中的 activeConversation 也从这里查找。

import { useCallback, useEffect, useState } from 'react'
import { chatApi } from '../api/chat'
import type { ApiError, Conversation } from '../types/chat'

export function useConversations() {
  const [conversations, setConversations] = useState<Conversation[]>([])
  // 初始为 true：首屏在列表返回前显示「加载中」，而不是先闪一下「暂无对话」
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)

  // 重新拉取列表。新建会话后也调用它，保证拿到服务端生成的 id、标题等字段
  const refresh = useCallback(async () => {
    setError(null)
    try {
      const data = await chatApi.listConversations()
      setConversations(data.items)
    } catch (e) {
      const message = e instanceof Error ? e.message : '加载会话列表失败'
      setError(message)
    } finally {
      setLoading(false)
    }
  }, [])

  // 组件挂载时加载一次
  useEffect(() => {
    void refresh()
  }, [refresh])

  // 新建会话：调 /chat/new 拿到 id，再刷新列表让它出现在侧边栏
  const createConversation = useCallback(async (workspace: string) => {
    const created = await chatApi.createConversation(workspace)
    await refresh()
    return created
  }, [refresh])

  // 删除会话：调软删除接口，成功后直接从本地列表移除，避免再请求一次
  const deleteConversation = useCallback(async (conversationId: string) => {
    await chatApi.deleteConversation(conversationId)
    setConversations((prev) => prev.filter((item) => item.id !== conversationId))
  }, [])

  return { conversations, loading, error, refresh, createConversation, deleteConversation }
}

// 把任意异常转成可展示的字符串
export function getErrorMessage(error: unknown): string {
  if (error instanceof Error) {
    return error.message
  }
  return String(error)
}

// 是否为 409 冲突错误：会话状态不匹配（如 pending 时发消息）或同一会话正忙。
// 遇到这类错误时前端会重拉一次历史，用服务端状态纠正本地状态
export function isStatusError(error: unknown): boolean {
  return typeof error === 'object' && error !== null && 'status' in error && (error as ApiError).status === 409
}
