import asyncio
import logging
import math

from collections.abc import AsyncGenerator
from fastapi import APIRouter, Depends, Query
from fastapi.responses import StreamingResponse
from langchain_core.messages import AIMessage, ToolMessage
from sqlalchemy.orm import Session
from typing import Any

from agents.agent import agents_map
from agents.agent_core import KEEP_RECENT, get_total_tokens, compact_messages, run_agent
from db.models import Conversation, ChatMessage
from db.session import get_db
from llm import get_llm
from schemas.base import PageResponse
from schemas.chat import (
    ToolCallSchema, ConversationSchema, ConversationStatus,
    NewChatRequest, NewChatResponse, ChatRequest, ChatResponse,
    ToolConfirmRequest,
    CompactRequest, CompactResponse
)
from schemas.exceptions import (
    ConversationNotFoundError, ConversationStatusError, ToolConfirmError, InvalidAgentError
)
from schemas.stream import ErrorEvent
from services.conversation import (
    add_new_conversation, get_session_history, messages_to_schema, is_pending_placeholder,
)
from tools.tool_executor import ToolStatus, execute_tool
from utils.conversation_lock import conversation_lock, conversation_lock_dependency
from utils.uuid import uuid_or_none

# 创建路由器实例，可以统一设置路径前缀和文档标签
router = APIRouter(
    prefix="/chat",
    tags=["Agent对话相关接口"]
)


# 查询已有对话列表
@router.get("/conversationList", response_model=PageResponse[ConversationSchema])
def get_conversation_list(
    page: int = Query(1, ge=1, description="页码，从1开始"),
    size: int = Query(10, ge=1, le=100, description="每页数量，最大100"),
    status: ConversationStatus | None = Query(None, description="按状态过滤；不传则返回除软删除外的全部会话"),
    agent_name: str | None = Query(None, description="按agent名称过滤"),
    db: Session = Depends(get_db)
) -> dict[str, Any]:
    query = db.query(Conversation)
    if status is None:
        # 软删除的会话默认不出现在列表中；前端需要查看已删除会话时显式传 status=deleted
        query = query.filter(Conversation.status != ConversationStatus.DELETED)
    else:
        query = query.filter(Conversation.status == status)
    if agent_name is not None:
        query = query.filter(Conversation.agent_name == agent_name)

    offset = (page - 1) * size
    total = query.count()
    conversations = (
        query.order_by(Conversation.updated_at.desc())
        .offset(offset)
        .limit(size)
        .all()
    )

    return {
        "total": total,
        "page": page,
        "size": size,
        "pages": math.ceil(total / size) if total > 0 else 0,
        "items": conversations
    }


# 对话历史查询
@router.get("/history", response_model=ChatResponse)
def get_history(
    conversation_id_str: str,
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = 0,
    db: Session = Depends(get_db)
) -> dict[str, Any]:
    conversation_id = uuid_or_none(conversation_id_str)
    if not conversation_id:
        raise ConversationNotFoundError()

    conversation = db.get(Conversation, conversation_id)
    if not conversation:
        raise ConversationNotFoundError()

    # limit 基于"请求时的 offset"计数，窗口右端固定为 offset + limit - 1：
    # 下面的向前对齐只会让左端外扩（把 ToolMessage 所属的 AIMessage 补进本页），
    # 不会像"对齐后再数 limit 条"那样把窗口右端的消息挤出去。
    # 这样首屏（尾部）不会丢最新消息，向上翻页的接缝也不会缺消息。
    max_index = offset + limit - 1

    # 根据offset查出来的messages有可能最前一条是ToolMessage，需要往前查找到AIMessage
    if offset > 0:
        first_message = (
            db.query(ChatMessage)
            .filter(
                ChatMessage.conversation_id == conversation_id,
                ChatMessage.index <= offset,
                ChatMessage.type != "tool"
            )
            .order_by(ChatMessage.index.desc())
            .first()
        )
        if first_message:
            offset = first_message.index
        else:
            # 正常会话的 index 0 一定是system消息，offset > 0 时向前回溯必然能查到非tool消息。
            # 查不到说明会话数据已损坏，属于服务端错误，交由全局异常处理器返回500并记录日志
            raise RuntimeError(f"会话数据损坏：conversation_id={conversation_id} 在 offset={offset} 之前不存在任何非tool消息")

    chat_messages = (
        db.query(ChatMessage)
        .filter(
            ChatMessage.conversation_id == conversation_id,
            ChatMessage.index >= offset,
            ChatMessage.index <= max_index
        )
        .order_by(ChatMessage.index)
        .all()
    )

    return {
        "conversation_id_str": conversation_id_str,
        "status": conversation.status,
        "chat_messages": messages_to_schema(chat_messages)
    }


# 对话接口，新建对话
@router.post("/new", response_model=NewChatResponse)
async def new_chat(payload: NewChatRequest, db: Session = Depends(get_db)) -> dict[str, Any]:
    """只创建会话（含system指令）并返回会话id，不执行agent。

    用户的第一条输入通过 POST /chat 发送，与"新建会话"和"发送消息"两个独立的前端动作对应。
    """
    conversation_meta = add_new_conversation(db, payload.agent_name, payload.workspace)
    db.commit()

    return {
        "conversation_id_str": str(conversation_meta.conversation.id),
        "workspace": conversation_meta.conversation.workspace
    }


# 对话接口，继续已有对话
@router.post("", response_model=ChatResponse)
async def chat(payload: ChatRequest, db: Session = Depends(get_db)) -> dict[str, Any]:
    conversation_id = uuid_or_none(payload.conversation_id_str)
    if not conversation_id:
        raise ConversationNotFoundError()

    # 同一会话的写操作串行化，锁内再读取历史，避免基于过期的上下文和状态执行
    async with conversation_lock(conversation_id):
        conversation_meta = get_session_history(db, conversation_id)
        if not conversation_meta:
            raise ConversationNotFoundError()

        # run_agent 现在是异步生成器：非流式接口只需把事件消费完，落库逻辑与流式接口完全一致
        async for _event in run_agent(
            db=db,
            user_message=payload.user_message,
            conversation_meta=conversation_meta,
            provider=payload.provider
        ):
            pass

        return {
            "conversation_id_str": str(conversation_meta.conversation.id),
            "status": conversation_meta.conversation.status,
            "chat_messages": messages_to_schema(conversation_meta.new_chat_messages)
        }


# 对话接口（流式版本）：以 SSE 逐帧推送本轮新生成的消息和工具事件。
# 请求体与非流式 /chat 完全一致，前端用 fetch + ReadableStream 消费（EventSource 不支持 POST）。
@router.post("/stream")
async def chat_stream(
        payload: ChatRequest,
        db: Session = Depends(get_db),
        # 锁冲突的 409 在依赖解析阶段抛出，此时响应尚未开始，可以正常返回错误状态码；
        # 锁在响应发送完毕后才释放，整个流式过程都在保护范围内（原因见该依赖的文档字符串）
        _lock: None = Depends(conversation_lock_dependency),
    ) -> StreamingResponse:
    conversation_id = uuid_or_none(payload.conversation_id_str)
    if not conversation_id:
        raise ConversationNotFoundError()

    async def event_generator() -> AsyncGenerator[str, None]:
        try:
            conversation_meta = get_session_history(db, conversation_id)
            if not conversation_meta:
                raise ConversationNotFoundError()

            async for event in run_agent(
                db=db,
                user_message=payload.user_message,
                conversation_meta=conversation_meta,
                provider=payload.provider,
            ):
                # 每个事件是一帧 SSE：data 内容为单行 JSON，事件类型在 payload 的 type 字段中
                yield f"data: {event.model_dump_json()}\n\n"
        except asyncio.CancelledError:
            # 客户端断开或用户点击「停止生成」：整轮回滚。
            # 若保留已 flush 的用户消息，会话里就会出现「只有 human、没有对应 AI 回复」的空洞，
            # 下次请求时上下文带着连续两条 human 消息，严格的模型接口会直接报错。
            # 回滚后前端会撤回乐观气泡并把原文回填输入框，用户可以直接重新发送。
            # 注意：已经执行的工具副作用（如写入的文件）无法撤销，这一点与回滚无关。
            # 这里显式调用 rollback 是为了表明意图；即使不写，session 关闭时也会自动回滚
            db.rollback()
            raise
        except Exception as e:
            # 响应头已经发出，无法再返回 HTTP 错误码，只能以事件形式告知前端
            db.rollback()
            logging.exception("流式对话执行失败：conversation_id=%s", conversation_id)
            yield f"data: {ErrorEvent(message=str(e) or '服务器内部错误').model_dump_json()}\n\n"
        # 注意：这里不需要手动 db.close()。get_db 是带 yield 的依赖，它的 finally
        # 注册在请求级的 AsyncExitStack 上，要等 StreamingResponse 的响应体发送完毕
        # 才会执行，与其他接口的清理时机一致

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            # 让 Nginx 等反向代理不要缓冲响应体，否则前端会等到最后才收到全部内容
            "X-Accel-Buffering": "no",
        },
    )


# 工具确认接口，用户确认同意或拒绝调用工具
@router.post("/toolConfirm", response_model=ToolCallSchema)
async def confirm_tool(payload: ToolConfirmRequest, db: Session = Depends(get_db)) -> dict[str, Any]:
    conversation_id = uuid_or_none(payload.conversation_id_str)
    if not conversation_id:
        raise ConversationNotFoundError()

    # 同一会话的写操作串行化，锁内再读取历史，避免基于过期的上下文和状态执行
    async with conversation_lock(conversation_id):
        conversation_meta = get_session_history(db, conversation_id)
        if not conversation_meta:
            raise ConversationNotFoundError()

        if conversation_meta.conversation.status != ConversationStatus.PENDING:
            raise ConversationStatusError("会话状态非pending，无需确认工具调用")

        agent = agents_map.get(conversation_meta.conversation.agent_name)
        if not agent:
            raise InvalidAgentError(conversation_meta.conversation.agent_name)

        # 是否还有其他工具在等待确认。pending 占位都位于其所属 AIMessage 之后，
        # 反向遍历会先经过这些占位再到达 AIMessage，所以可以在遍历时顺带记录，
        # 不必在确认完成后重新扫描整个消息列表
        has_pending = False

        for message in reversed(conversation_meta.messages):
            if isinstance(message, ToolMessage):
                if message.tool_call_id == payload.tool_call_id:
                    # 同一个 tool_call 已有结果，说明之前确认过
                    if not is_pending_placeholder(message):
                        raise ToolConfirmError("工具已确认过，无需再次确认")
                    continue
                # 与本次确认无关、但仍在等待确认的工具：会话需要保持 pending
                if is_pending_placeholder(message):
                    has_pending = True

            elif isinstance(message, AIMessage):
                tool_call = next((x for x in message.tool_calls if x["id"] == payload.tool_call_id), None)
                if not tool_call:
                    raise ToolConfirmError("错误的tool_call_id，请检查")

                if not payload.confirm:
                    tool_status, tool_result = ToolStatus.BLOCKED, "用户拒绝了此操作"
                else:
                    tool_status, tool_result = await execute_tool(
                        tool_call["name"], tool_call["args"], agent.tool_map, conversation_meta.conversation.workspace, True
                    )

                # 定位 pending 占位消息并用确认结果替换，index 保持不变
                placeholder_index = conversation_meta.find_message_index(db, tool_call["id"])
                if placeholder_index is None:
                    raise ToolConfirmError("找不到该工具的待确认记录，请刷新后重试")
                conversation_meta.replace_message(db, placeholder_index, ToolMessage(
                    content=str(tool_result),
                    tool_call_id=tool_call["id"],
                    status="error" if tool_status == ToolStatus.BLOCKED else "success"
                ))

                # 只要仍存在其他工具在等待确认，会话就继续保持 pending，等待用户逐个处理；
                # 否则说明本轮工具都已有结果，会话转回 active，允许继续调用模型。
                # 这里不再用「ToolMessage 数量 == tool_calls 数量」判断：非法工具调用
                # 也会生成一条用于提醒模型重试的 ToolMessage，会被误计入导致提前转 active
                if not has_pending:
                    conversation_meta.conversation.status = ConversationStatus.ACTIVE
                db.commit()

                return {
                    "id": payload.tool_call_id,
                    "name": tool_call["name"],
                    "args": tool_call["args"],
                    "status": "error" if tool_status == ToolStatus.BLOCKED else "success",
                    "tool_result": tool_result
                }
            else:
                raise ConversationStatusError("会话状态出错，异常处于pending状态")

        raise ConversationStatusError("会话状态出错，异常处于pending状态")


# 对话压缩接口，压缩对应对话历史。返回True说明成功进行压缩，返回false说明未达到条件，没有压缩
@router.post("/compact", response_model=CompactResponse)
async def compact(payload: CompactRequest, db: Session = Depends(get_db)) -> dict[str, Any]:
    conversation_id = uuid_or_none(payload.conversation_id_str)
    if not conversation_id:
        raise ConversationNotFoundError()

    # 压缩会修改 in_context / recent_compact / context_summary，与 chat / toolConfirm 互斥
    async with conversation_lock(conversation_id):
        conversation_meta = get_session_history(db, conversation_id)
        if not conversation_meta:
            raise ConversationNotFoundError()

        # 与 chat 接口保持一致：只有 active 状态才能压缩。
        # pending 时会话里存在「等待确认」的工具占位，压缩会把它连同所属的 AIMessage 一起
        # 压成摘要，既让摘要描述一个尚未发生的操作，也可能把 AIMessage 和它的占位拆开
        if conversation_meta.conversation.status != ConversationStatus.ACTIVE:
            raise ConversationStatusError("会话状态非active，不可压缩")

        if len(conversation_meta.messages) < (KEEP_RECENT + 1):
            return {"result": False, "reason": "消息数过少，未执行压缩"}

        tokens = get_total_tokens(next((x for x in reversed(conversation_meta.messages) if isinstance(x, AIMessage)), None))
        if tokens < 1000:
            return {"result": False, "reason": "token数过少，未执行压缩"}

        result, reason = await compact_messages(db, conversation_meta, get_llm(payload.provider))
        return {"result": result, "reason": reason}


# 对话接口，删除对话（软删除：标记为deleted，记录与消息仍保留在库中）
@router.delete("/delete/{conversation_id_str}", status_code=204)
async def delete_conversation(conversation_id_str: str, db: Session = Depends(get_db)) -> None:
    conversation_id = uuid_or_none(conversation_id_str)
    if not conversation_id:
        raise ConversationNotFoundError()

    # 与chat/toolConfirm/compact互斥：避免在会话写入过程中并发标记删除
    async with conversation_lock(conversation_id):
        conversation = db.get(Conversation, conversation_id)
        if not conversation or conversation.status == ConversationStatus.DELETED:
            raise ConversationNotFoundError()

        conversation.status = ConversationStatus.DELETED
        db.commit()
