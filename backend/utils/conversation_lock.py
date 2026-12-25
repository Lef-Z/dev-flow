import asyncio
import uuid

from collections import defaultdict
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from schemas.chat import ChatRequest
from schemas.exceptions import ConversationBusyError, ConversationNotFoundError
from utils.uuid import uuid_or_none

# 每个会话一把锁，串行化同一会话上的写操作（chat / toolConfirm / compact）。
# 仅在单进程内有效：多个 worker 各有独立的字典，跨进程互斥需要依赖数据库约束兜底。
_conversation_locks: defaultdict[uuid.UUID, asyncio.Lock] = defaultdict(asyncio.Lock)


async def conversation_lock_dependency(
        payload: ChatRequest,
) -> AsyncGenerator[None, None]:
    """conversation_lock 的 FastAPI 依赖版本，专供流式接口使用。
    为什么流式接口不能像其他接口那样在函数体里 async with conversation_lock(...)：
    端点函数返回 StreamingResponse 时会立刻退出 async with，而生成器要到响应发送阶段才运行，
    结果锁只保护了「构造响应对象」这一瞬间，真正的 agent 执行过程反而在锁外。

    依赖的执行时机正好合适：获取发生在依赖解析阶段（早于响应开始，锁冲突的 409 能正常返回），
    释放发生在响应发送完毕之后（StreamingResponse 的整个流都在锁的保护范围内）。
    """
    conversation_id = uuid_or_none(payload.conversation_id_str)
    if not conversation_id:
        raise ConversationNotFoundError()

    lock = _conversation_locks[conversation_id]
    if lock.locked():
        raise ConversationBusyError()
    async with lock:
        yield

@asynccontextmanager
async def conversation_lock(conversation_id: uuid.UUID) -> AsyncGenerator[None, None]:
    lock = _conversation_locks[conversation_id]
    if lock.locked():
        # 已有请求正在处理该会话时直接拒绝，不排队：排队的请求会基于过期的意图执行
        # （例如用户重复点击发送，会得到两次回答）
        raise ConversationBusyError()
    async with lock:
        yield
