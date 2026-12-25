// 打字机效果：把服务端到达速度不均匀的文字片段，平滑成固定速率的逐字输出。
//
// 为什么需要缓冲队列：模型输出的节奏波动很大，有时一个 chunk 带来几十个字，有时几百毫秒没有新内容。
// 如果直接把每个片段渲染出来，视觉上会一顿一顿的。这里让片段先进入队列，再由定时器匀速取出，
// 服务端快的时候攒着慢慢显示，服务端慢的时候队列自然清空。

import { useCallback, useEffect, useRef, useState } from 'react'

// 每次定时器触发的间隔（毫秒）。30ms 大约相当于每秒 33 帧，视觉上足够流畅
const TICK_MS = 30
// 每次默认取出的字符数。中文一字约等于一个字符宽度，3 字/tick 约为每秒 100 字
const CHARS_PER_TICK = 3
// 队列积压超过这个长度时加速追赶，避免服务端输出很快时前端落后太多
const CATCH_UP_THRESHOLD = 120

export function useTypewriter() {
  // 已经显示出来的文本，直接交给 React 渲染
  const [visibleText, setVisibleText] = useState('')
  // 尚未显示的文本队列，用 ref 保存以避免高频 setState
  const queueRef = useRef('')
  // 定时器句柄，组件卸载或流结束时清理
  const timerRef = useRef<ReturnType<typeof setInterval> | null>(null)
  // 流是否已经结束。结束后若队列还有剩余，会立即全部显示
  const finishedRef = useRef(false)

  const flush = useCallback(() => {
    // 停止定时器，把队列里剩余的内容一次性显示完
    if (timerRef.current !== null) {
      clearInterval(timerRef.current)
      timerRef.current = null
    }
    const remaining = queueRef.current
    queueRef.current = ''
    if (remaining.length > 0) {
      setVisibleText((prev) => prev + remaining)
    }
  }, [])

  const startTimer = useCallback(() => {
    if (timerRef.current !== null) {
      return
    }
    timerRef.current = setInterval(() => {
      const queue = queueRef.current
      if (queue.length === 0) {
        // 队列暂时为空：若流已结束则彻底停止，否则保持定时器运行等待后续片段
        if (finishedRef.current) {
          flush()
        }
        return
      }
      // 积压越多取得越多：正常情况下匀速，落后时加速，保证用户不会等太久
      const chars = queue.length > CATCH_UP_THRESHOLD
        ? Math.ceil(queue.length / 10)
        : CHARS_PER_TICK
      setVisibleText((prev) => prev + queue.slice(0, chars))
      queueRef.current = queue.slice(chars)
    }, TICK_MS)
  }, [flush])

  // 服务端推来新的文字片段
  const push = useCallback((delta: string) => {
    if (!delta) {
      return
    }
    // 流已经结束：不再做动画，直接显示，避免定时器被重新启动
    if (finishedRef.current) {
      setVisibleText((prev) => prev + delta)
      return
    }
    queueRef.current += delta
    startTimer()
  }, [startTimer])

  // 流结束：立即显示剩余内容，并标记结束，让定时器在队列清空后自行停止
  const finish = useCallback(() => {
    finishedRef.current = true
    // 流已结束，不会再有新片段：立即把剩余内容全部显示，不做动画
    flush()
  }, [flush])

  // 组件卸载时清理定时器，避免内存泄漏
  useEffect(() => () => {
    if (timerRef.current !== null) {
      clearInterval(timerRef.current)
    }
  }, [])

  return { visibleText, push, finish }
}
