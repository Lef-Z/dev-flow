import uuid

from datetime import datetime
from pydantic import BaseModel, ConfigDict, Field
from typing import Any


class ConversationSchema(BaseModel):
    id: uuid.UUID
    title: str
    status: str
    message_count: int
    created_at: datetime
    updated_at: datetime

    # Pydantic v2 关键配置：允许直接从数据库 ORM 对象读取属性并转换
    model_config = ConfigDict(from_attributes=True)

class ChatRequest(BaseModel):
    user_message: str
    conversation_id_str: str | None = None
    provider: str = "cannbot"

class ChatMessageSchema(BaseModel):
    id: uuid.UUID
    conversation_id: uuid.UUID
    index: int
    role: str
    content: str
    tool_calls: list[dict[str, Any]] = Field(default_factory=list)
    tool_call_id: str | None
    created_at: datetime

    # Pydantic v2 关键配置：允许直接从数据库 ORM 对象读取属性并转换
    model_config = ConfigDict(from_attributes=True)

class ChatResponse(BaseModel):
    conversation_id_str: str
    chat_messages: list[ChatMessageSchema] = Field(default_factory=list)