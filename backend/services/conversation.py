import json
import logging
import uuid

from dataclasses import dataclass, field

from langchain_core.messages import (
    BaseMessage, SystemMessage, HumanMessage, AIMessage, ToolMessage,
    message_to_dict, _message_from_dict
)

from sqlalchemy.orm import Session

from agents.agent import agents_map
from db.models import Conversation, ChatMessage
from schemas.chat import ChatMessageSchema, ToolCallSchema
from schemas.exceptions import InvalidAgentError, InvalidWorkspaceError
from utils.workspace import resolve_workspace_dir

logger = logging.getLogger(__name__)


# 一轮对话的元数据，存放对话信息、新增信息，提供各种方法
@dataclass
class ConversationMeta():
    conversation: Conversation
    messages: list[BaseMessage] = field(default_factory=list)
    new_chat_messages: list[ChatMessage] = field(default_factory=list)

    # 存入对话过程中的每一条信息
    def add_new_message(self, db: Session, message: BaseMessage) -> None:
        # 先将新消息加入消息列表
        self.messages.append(message)
    
        chatMessage = ChatMessage(
            conversation_id=self.conversation.id,
            type=message.type,
            index=self.conversation.message_count,
            payload=message_to_dict(message)
        )
    
        db.add(chatMessage)
        db.flush()
        # conversation中的消息数量+1
        self.conversation.message_count += 1
        self.new_chat_messages.append(chatMessage)


def add_new_conversation(
        db: Session,
        agent_name: str,
        workspace: str,
    ) -> ConversationMeta:

    agent = agents_map.get(agent_name)
    if not agent:
        raise InvalidAgentError(agent_name)

    try:
        workspace_dir = resolve_workspace_dir(workspace)
    except (NotADirectoryError, OSError):
        raise InvalidWorkspaceError(workspace) from None

    conversation = Conversation(agent_name=agent_name, workspace=str(workspace_dir))
    db.add(conversation)
    db.flush()

    conversation_meta = ConversationMeta(conversation=conversation)
    system_prompt = agent.system_prompt.format(workspace=workspace_dir)
    conversation_meta.add_new_message(db, SystemMessage(content=system_prompt))

    return conversation_meta


# 获取对话历史
def get_session_history(
        db: Session,
        conversation_id: uuid.UUID | None
    ) -> ConversationMeta | None:
    if not conversation_id:
        return None

    conversation = db.get(Conversation, conversation_id)
    if not conversation:
        return None

    chat_messages = (
        db.query(ChatMessage)
        .filter(
            ChatMessage.conversation_id == conversation_id,
            ChatMessage.in_context == True
        )
        .order_by(ChatMessage.index)
        .all()
    )

    return ConversationMeta(
        conversation=conversation,
        messages=[
            _message_from_dict(chat_message.payload) for chat_message in chat_messages
        ]
        if not conversation.context_summary else
        [
            _message_from_dict(chat_messages[0].payload),
            HumanMessage(content=conversation.context_summary),
            *(_message_from_dict(chat_message.payload) for chat_message in chat_messages[1:])
        ]
    )


def stable_invalid_tool_call_id(ai_index: int, ordinal: int) -> str:
    """为缺少id的非法工具调用生成稳定的展示层id。

    同一轮AIMessage内按出现次序编号，保证唯一且可复现；仅用于ToolMessage配对和
    前端展示，不会写回AIMessage，也不会进入发给模型的消息内容。
    """
    return f"invalid-{ai_index}-{ordinal}"


def messages_to_schema(chat_messages: list[ChatMessage]) -> list[ChatMessageSchema]:
    messages_schema: list[ChatMessageSchema] = []

    for chat_message in chat_messages:
        message = _message_from_dict(chat_message.payload)

        if isinstance(message, SystemMessage):
            continue    # system提示不对外输出
        elif isinstance(message, HumanMessage):
            messages_schema.append(ChatMessageSchema(
                conversation_id=chat_message.conversation_id,
                index=chat_message.index,
                type="human",
                content=message.text,
                created_at=chat_message.created_at
            ))
        elif isinstance(message, AIMessage):
            tool_calls_schema = [
                ToolCallSchema(
                    id=tool_call["id"] or "",
                    name=tool_call["name"],
                    args=tool_call["args"],
                    status="pending"
                )
                for tool_call in message.tool_calls
            ]

            # 非法工具调用（如参数JSON被截断）也必须出现在DTO中：
            # run_agent会为它们写入对应的ToolMessage，如果这里不映射，配对时会误判为孤儿消息
            for ordinal, invalid_tool_call in enumerate(message.invalid_tool_calls):
                raw_args = invalid_tool_call.get("args")
                try:
                    args = json.loads(raw_args, strict=False)
                except (json.JSONDecodeError, TypeError):
                    args = {}    # 解析失败正是它进入invalid列表的原因
                if not isinstance(args, dict):
                    args = {}

                # 与run_agent写入ToolMessage时使用同一套id规则，保证能够配对
                invalid_id = invalid_tool_call.get("id") or stable_invalid_tool_call_id(chat_message.index, ordinal)
                tool_calls_schema.append(ToolCallSchema(
                    id=invalid_id,
                    name=invalid_tool_call.get("name") or "",
                    args=args,
                    status="error",
                    tool_result=invalid_tool_call.get("error")
                ))

            messages_schema.append(ChatMessageSchema(
                conversation_id=chat_message.conversation_id,
                index=chat_message.index,
                type="ai",
                content=message.text,
                tool_calls=tool_calls_schema,
                created_at=chat_message.created_at
            ))
        elif isinstance(message, ToolMessage):
            ai_message = next((x for x in reversed(messages_schema) if x.type == "ai"), None)
            if not ai_message:
                # 孤儿ToolMessage（前面没有任何AIMessage）属于数据异常：
                # 跳过并记录日志，避免单条坏数据导致整个历史接口不可用
                logger.warning(
                    "跳过孤儿ToolMessage：前面不存在AIMessage，conversation_id=%s index=%s tool_call_id=%s",
                    chat_message.conversation_id, chat_message.index, message.tool_call_id
                )
                continue

            tool_call = next((x for x in ai_message.tool_calls if x.id == message.tool_call_id), None)
            if not tool_call:
                # tool_call_id对不上（数据损坏或历史遗留），同样跳过而不是让整个接口500
                logger.warning(
                    "跳过无法配对的ToolMessage：tool_call_id=%s，conversation_id=%s index=%s",
                    message.tool_call_id, chat_message.conversation_id, chat_message.index
                )
                continue

            tool_call.tool_result=message.text
            tool_call.status=message.status
        else:
            raise RuntimeError(f"无法识别的消息类型：{message.type}")

    return messages_schema
