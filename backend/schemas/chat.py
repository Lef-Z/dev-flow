import uuid

from datetime import datetime
from pydantic import BaseModel, ConfigDict, Field
from typing import Any, Literal

from constants import ConversationStatus


class ConversationSchema(BaseModel):
    id: uuid.UUID
    title: str
    status: ConversationStatus
    message_count: int
    agent_name: str
    workspace: str
    created_at: datetime
    updated_at: datetime

    # Pydantic v2 关键配置：允许直接从数据库 ORM 对象读取属性并转换
    model_config = ConfigDict(from_attributes=True)

class ToolCallSchema(BaseModel):
    id: str
    name: str
    args: dict[str, Any]
    # status 含义：
    # - running：工具正在自动执行（仅流式接口的 tool_call 事件中出现）
    # - pending：等待用户确认
    # - interrupted：该轮被用户中断，工具没有留下结果（仅 history 接口会出现）
    # - success / error：已执行完毕
    # history / toolConfirm 接口读取的是数据库，不存在「正在执行」的中间状态，不会返回 running
    status: Literal["success", "error", "pending", "running", "interrupted"]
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
    workspace: str   # 会话的工作目录，必须是已存在的目录

class NewChatResponse(BaseModel):
    conversation_id_str: str
    workspace: str

class ChatRequest(BaseModel):
    user_message: str | None = None
    conversation_id_str: str
    provider: str = "cannbot"
    
class ChatResponse(BaseModel):
    conversation_id_str: str
    status: ConversationStatus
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
