import asyncio
import uuid

from collections import defaultdict
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from schemas.exceptions import ConversationBusyError

# 每个会话一把锁，串行化同一会话上的写操作（chat / toolConfirm / compact）。
# 仅在单进程内有效：多个 worker 各有独立的字典，跨进程互斥需要依赖数据库约束兜底。
_conversation_locks: defaultdict[uuid.UUID, asyncio.Lock] = defaultdict(asyncio.Lock)


@asynccontextmanager
async def conversation_lock(conversation_id: uuid.UUID) -> AsyncGenerator[None, None]:
    lock = _conversation_locks[conversation_id]
    if lock.locked():
        # 已有请求正在处理该会话时直接拒绝，不排队：排队的请求会基于过期的意图执行
        # （例如用户重复点击发送，会得到两次回答）
        raise ConversationBusyError()
    async with lock:
        yield
