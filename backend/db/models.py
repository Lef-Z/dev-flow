import uuid

from datetime import datetime
from typing import Any

from sqlalchemy import JSON, DateTime, ForeignKey, Integer, String, Text, Uuid, func
from sqlalchemy.orm import Mapped, mapped_column

from db.session import Base


# 持久的对话记录
class Conversation(Base):
    __tablename__ = "conversations"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    title: Mapped[str] = mapped_column(String(300), default="默认会话")  # 会话标题，与原始消息正文分开
    status: Mapped[str] = mapped_column(String(80), default="active", index=True)  # 会话生命周期状态
    message_count: Mapped[int] = mapped_column(Integer, default=0)  # 维护的消息计数，不是 token 总量
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), index=True)


# 持久的原始消息
class ChatMessage(Base):
    __tablename__ = "chat_messages"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)  # 持久消息身份，翻页/反馈/精确回忆用它
    conversation_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("conversations.id"), nullable=True, index=True)  # 隔离同仓库多段讨论
    index: Mapped[int] = mapped_column(Integer, index=True) # 此条消息在所有消息中的顺序编号
    role: Mapped[str] = mapped_column(String(40), index=True)  # user/assistant/system/tool 等消息角色
    content: Mapped[str | None] = mapped_column(Text)  # 原始消息正文
    tool_calls: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)  # 本消息对应调用轨迹，assistant角色使用
    tool_call_id: Mapped[str | None] = mapped_column(String(64), index=True)   # ToolMessage对应工具调用id，tool角色使用
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), index=True)
