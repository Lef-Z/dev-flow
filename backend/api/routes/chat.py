import math
import utils

from fastapi import APIRouter, HTTPException, Depends, Query
from sqlalchemy.orm import Session
from typing import Any

from agents.agent_core import run_agent
from db.models import Conversation, ChatMessage
from db.session import get_db
from schemas.base import PageResponse
from schemas.chat import ConversationSchema, ChatRequest, ChatResponse
from services.conversation import messages_to_schema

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
    db: Session = Depends(get_db)
) -> dict[str, Any]:
    offset = (page - 1) * size
    total = db.query(Conversation).count()
    conversations = (
        db.query(Conversation)
        .order_by(Conversation.updated_at.desc())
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
    offset: int = -1,
    db: Session = Depends(get_db)
) -> dict[str, Any]:
    conversation_id = utils.uuid_or_none(conversation_id_str)
    if not conversation_id:
        raise HTTPException(status_code=404, detail="未找到指定对话。")

    conversation = db.get(Conversation, conversation_id)
    if not conversation:
        raise HTTPException(status_code=404, detail="未找到指定对话。")

    chat_messages = (
        db.query(ChatMessage)
        .filter(
            ChatMessage.conversation_id == conversation_id,
            ChatMessage.index > offset
        )
        .order_by(ChatMessage.index)
        .limit(limit)
        .all()
    )

    return {
        "conversation_id_str": conversation_id_str,
        "status": conversation.status,
        "chat_messages": messages_to_schema(chat_messages)
    }


# 对话接口，创建新对话或继续已有对话
@router.post("", response_model=ChatResponse)
def chat(payload: ChatRequest, db: Session = Depends(get_db)) -> dict[str, Any]:
    conversation_meta = run_agent(
        db=db,
        user_message=payload.user_message,
        conversation_id=utils.uuid_or_none(payload.conversation_id_str),
        provider=payload.provider
    )

    return {
        "conversation_id_str": str(conversation_meta.conversation.id),
        "status": conversation_meta.conversation.status,
        "chat_messages": messages_to_schema(conversation_meta.new_chat_messages)
    }