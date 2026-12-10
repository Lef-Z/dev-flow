import uuid

from datetime import datetime
from pydantic import BaseModel, ConfigDict, Field
from typing import Any, Literal


class ConversationSchema(BaseModel):
    id: uuid.UUID
    title: str
    status: str
    message_count: int
    created_at: datetime
    updated_at: datetime

    # Pydantic v2 关键配置：允许直接从数据库 ORM 对象读取属性并转换
    model_config = ConfigDict(from_attributes=True)

class ToolCallSchema(BaseModel):
    id: str
    name: str
    args: dict[str, Any]
    status: Literal["success", "error", "pending"]
    tool_result: str | None = None

class ChatMessageSchema(BaseModel):
    conversation_id: uuid.UUID | None
    index: int
    type: str
    content: str | None
    tool_calls: list[ToolCallSchema] = Field(default_factory=list)
    created_at: datetime

class NewChatRequest(BaseModel):
    agent_name: str = "base"
    user_message: str   # 新对话user_message为必填
    provider: str = "cannbot"

class ChatRequest(BaseModel):
    user_message: str | None = None
    conversation_id_str: str
    provider: str = "cannbot"
    
class ChatResponse(BaseModel):
    conversation_id_str: str
    status: Literal["active", "error", "pending"]
    chat_messages: list[ChatMessageSchema] = Field(default_factory=list)

class ToolConfirmRequest(BaseModel):
    conversation_id_str: str
    tool_call_id: str
    confirm: bool

class CompactRequest(BaseModel):
    conversation_id_str: str
    provider: str = "cannbot"

class CompactResponse(BaseModel):
    result: bool
    reason: str
