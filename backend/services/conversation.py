import uuid

from dataclasses import dataclass, field

from langchain_core.messages import (
    BaseMessage, SystemMessage, HumanMessage, AIMessage, ToolMessage,
    message_to_dict, _message_from_dict
)

from sqlalchemy.orm import Session

from agents.agent import agents_map
from db.models import Conversation, ChatMessage
from schemas.exceptions import InvalidAgentError
from schemas.chat import ChatMessageSchema, ToolCallSchema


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
        user_message: str
    ) -> ConversationMeta:

    agent = agents_map.get(agent_name)
    if not agent:
        raise InvalidAgentError(agent_name)

    conversation = Conversation(title=user_message[:300], agent_name=agent_name)
    db.add(conversation)
    db.flush()

    conversation_meta = ConversationMeta(conversation=conversation)
    conversation_meta.add_new_message(db, SystemMessage(content=agent.system_prompt))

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
            messages_schema.append(ChatMessageSchema(
                conversation_id=chat_message.conversation_id,
                index=chat_message.index,
                type="ai",
                content=message.text,
                tool_calls=[
                    ToolCallSchema(
                        id=tool_call["id"] or "",
                        name=tool_call["name"],
                        args=tool_call["args"],
                        status="pending"
                    )
                    for tool_call in message.tool_calls
                ],
                created_at=chat_message.created_at
            ))
        elif isinstance(message, ToolMessage):
            ai_message = next((x for x in reversed(messages_schema) if x.type == "ai"), None)
            if not ai_message:
                raise RuntimeError(f"出现不符合规范的ToolMessage， id={str(message.id)}")

            tool_call = next((x for x in ai_message.tool_calls if x.id == message.tool_call_id), None)
            if not tool_call:
                raise RuntimeError(f"出现不符合规范的ToolMessage， id={str(message.id)}")

            tool_call.tool_result=message.text
            tool_call.status=message.status
        else:
            raise RuntimeError(f"无法识别的消息类型：{message.type}")

    return messages_schema
