from langchain_core.messages import SystemMessage, HumanMessage, AIMessage, ToolMessage, _message_from_dict

from db.models import ChatMessage
from schema.chat import ChatMessageSchema, ToolCallSchema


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
                        id=tool_call.get("id"), # 反序列化后的tool_call是dict，所以只能用get，下同
                        name=tool_call.get("name"),
                        args=tool_call.get("args"),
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
