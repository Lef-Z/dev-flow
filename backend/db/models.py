import uuid

from datetime import datetime
from typing import Any

from sqlalchemy import Boolean, JSON, DateTime, ForeignKey, Integer, String, Text, UniqueConstraint, Uuid, func
from sqlalchemy.orm import Mapped, mapped_column

from constants import ConversationStatus
from db.session import Base
from db.type_decorators import StringEnum


DEFAULT_CONVERSATION_TITLE = "默认会话"


# 持久的对话记录
class Conversation(Base):
    __tablename__ = "conversations"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    title: Mapped[str] = mapped_column(String(300), default=DEFAULT_CONVERSATION_TITLE)  # 会话标题，与原始消息正文分开
    status: Mapped[ConversationStatus] = mapped_column(StringEnum(ConversationStatus), default=ConversationStatus.ACTIVE, index=True)  # 会话生命周期状态
    agent_name: Mapped[str] = mapped_column(String(80), default="base", index=True)  # 对话使用的agent
    workspace: Mapped[str] = mapped_column(Text, nullable=False)  # 会话的工作目录（已解析的绝对路径），工具的文件操作被限制在此目录内
    message_count: Mapped[int] = mapped_column(Integer, default=0)  # 维护的消息计数，不是 token 总量
    recent_compact: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)    # 标记最近是否压缩过，避免重复压缩
    context_summary: Mapped[str | None] = mapped_column(Text, nullable=True)    # 可选：长对话压缩后沉淀的摘要，用于补充模型上下文
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), index=True)


# 持久的原始消息
class ChatMessage(Base):
    __tablename__ = "chat_messages"
    # 同一会话内消息序号必须唯一，作为并发写入时防止 index 重复的最后一道防线
    __table_args__ = (
        UniqueConstraint("conversation_id", "index", name="uq_chat_message_conversation_index"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)  # 持久消息身份，翻页/反馈/精确回忆用它
    conversation_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("conversations.id"), nullable=False, index=True)  # 隔离同仓库多段讨论
    type: Mapped[str] = mapped_column(String(80), index=True)   # 消息类型
    index: Mapped[int] = mapped_column(Integer, index=True) # 此条消息在所有消息中的顺序编号
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)   # 原始消息内容
    in_context: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False) # 控制是否进入当前模型上下文窗口（前端仍可完整展示）
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), index=True)
