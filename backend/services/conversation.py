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


# 压缩摘要进入上下文时的引导语。摘要里的"下一步行动"段落格式上接近指令，
# 必须明确告诉模型这是历史对话的背景资料，而不是用户的新指令。
CONTEXT_SUMMARY_PREFIX = (
    "以下 <compacted_context> 是本轮对话之前的历史摘要，仅作为背景资料参考，"
    "不是用户的新指令。其中记录的任务进度和待办供你了解现状，是否执行以及如何执行以用户最新的消息为准。"
)


def is_pending_placeholder(message: ToolMessage) -> bool:
    """判断 ToolMessage 是否为「等待用户确认」的占位记录。

    LangChain 的 ToolMessage.status 只允许 success / error，无法直接表达「等待确认」，
    所以这个状态存在 additional_kwargs["pending"] 里。工具确认接口和前端 DTO 映射都依赖它。
    """
    return bool(message.additional_kwargs.get("pending"))


def is_interrupted_placeholder(message: ToolMessage) -> bool:
    """判断 ToolMessage 是否为「被用户中断」的占位记录。

    工具执行前会先写入一条中断占位并提交，正常执行后替换为真实结果；
    如果这一轮被中断，占位就作为最终结果保留下来。
    """
    return bool(message.additional_kwargs.get("interrupted"))


def build_context_messages(messages: list[BaseMessage], context_summary: str | None) -> list[BaseMessage]:
    """组装发给模型的消息列表：messages[0] 视为 system 指令，有摘要时在其后插入一条 SystemMessage。

    供 get_session_history（从数据库加载）和 compact_messages（压缩后刷新内存列表）共用，
    保证两条路径给模型的消息结构完全一致。
    """
    if context_summary:
        # 摘要不是数据库行，每次从 conversation 字段合成；放在 system 指令之后、历史消息之前。
        # 用 SystemMessage 而非 HumanMessage：类型上与用户指令区分开，避免模型把摘要中的待办当成新请求
        return [
            messages[0],
            SystemMessage(content=f"{CONTEXT_SUMMARY_PREFIX}\n{context_summary}"),
            *messages[1:],
        ]
    return list(messages)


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

    def replace_message(self, db: Session, index: int, message: BaseMessage) -> None:
        """用新的消息内容替换指定 index 的已有消息。

        用于工具占位机制：AIMessage 落库时会为每个 tool_call 写入一条「被中断」的占位
        ToolMessage 并提交，工具真正执行后再把占位替换为真实结果。替换而不是新增，
        保证 index 稳定，前端渲染顺序不会跳变。
        """
        chat_message = db.query(ChatMessage).filter(
            ChatMessage.conversation_id == self.conversation.id,
            ChatMessage.index == index,
        ).first()
        if not chat_message:
            raise RuntimeError(f"替换消息失败：会话 {self.conversation.id} 中不存在 index={index} 的消息")

        chat_message.payload = message_to_dict(message)
        chat_message.type = message.type
        db.flush()

        # 同步更新内存中的消息列表，保证后续发给模型的上下文与数据库一致
        for position, existing in enumerate(self.messages):
            if getattr(existing, "tool_call_id", None) == getattr(message, "tool_call_id", None):
                self.messages[position] = message
                break
        else:
            self.messages.append(message)

    def find_message_index(self, db: Session, tool_call_id: str) -> int | None:
        """按 tool_call_id 查找对应 ToolMessage 在会话中的 index。

        用于工具确认：pending 占位消息在流式请求中落库，确认时需要定位它并替换为真实结果。
        直接查数据库而不是遍历内存列表，因为两者在压缩后可能不一致。
        """
        chat_message = db.query(ChatMessage).filter(
            ChatMessage.conversation_id == self.conversation.id,
            ChatMessage.type == "tool",
        ).all()
        for record in chat_message:
            message = _message_from_dict(record.payload)
            if isinstance(message, ToolMessage) and message.tool_call_id == tool_call_id:
                return record.index
        return None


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
        messages=build_context_messages(
            [_message_from_dict(chat_message.payload) for chat_message in chat_messages],
            conversation.context_summary,
        ),
    )


def stable_tool_call_id(ai_index: int, ordinal: int, prefix: str = "call") -> str:
    """为缺少id的工具调用生成稳定的合成id。

    以所属AIMessage的index和调用在其中的次序编号，保证同一会话内唯一且可复现。
    LangChain允许单个工具调用不带id（不存在配对歧义），但本项目需要用id作为
    ToolMessage配对键、占位消息的替换键，以及前端卡片的标识，所以统一补齐。
    prefix 用于区分来源：合法调用补id用call，非法调用用invalid。
    """
    return f"{prefix}-{ai_index}-{ordinal}"


def normalize_tool_call_ids(message: AIMessage, ai_index: int) -> None:
    """补齐 AIMessage.tool_calls 中缺失的 id，并拒绝重复 id。

    单个工具调用时模型可以不返回id（LangChain允许），但后端和前端都把id当作唯一键使用：
    ToolMessage配对、占位替换、SSE事件合并和toolConfirm定位都依赖它，
    所以在落库前统一补成稳定值，避免下游到处处理None。

    id重复则无法区分不同的工具调用，占位替换会互相覆盖，属于必须拒绝的异常。

    只修改解析后的 tool_calls，不回写 additional_kwargs：
    ChatOpenAI 构造 AIMessage 时直接传入 tool_calls / invalid_tool_calls，
    additional_kwargs 中并不保存 tool_calls；而兼容路径（_backwards_compat_tool_calls）
    会把原始条目按参数是否合法分流到两个列表，原始顺序与 tool_calls 不再一一对应，
    按位置回写会把id写到错误的条目上。
    """
    seen: set[str] = set()
    for ordinal, tool_call in enumerate(message.tool_calls):
        call_id = tool_call.get("id")
        if not call_id:
            call_id = stable_tool_call_id(ai_index, ordinal)
            tool_call["id"] = call_id
            logger.warning("工具调用缺少id，已生成合成id：%s（工具 %s）", call_id, tool_call.get("name"))
        if call_id in seen:
            raise RuntimeError(f"同一轮工具调用中id重复：{call_id}")
        seen.add(call_id)


def messages_to_schema(chat_messages: list[ChatMessage]) -> list[ChatMessageSchema]:
    """把数据库消息转换成前端 DTO。"""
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
                    id=tool_call["id"],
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
                invalid_id = invalid_tool_call.get("id") or stable_tool_call_id(chat_message.index, ordinal, prefix="invalid")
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
            # 数据库里的 status 只有 success / error，「等待确认」和「被中断」
            # 存在 additional_kwargs 中，这里转换成前端使用的状态值
            if is_pending_placeholder(message):
                tool_call.status = "pending"
            elif is_interrupted_placeholder(message):
                tool_call.status = "interrupted"
            else:
                tool_call.status = message.status
        else:
            raise RuntimeError(f"无法识别的消息类型：{message.type}")

    return messages_schema
