# Agent核心运行文件，当需要debug时给set_debug()解开注释

from collections.abc import Iterator

# from langchain_core.globals import set_debug
from langchain_core.messages import BaseMessage, SystemMessage, HumanMessage, AIMessage, ToolMessage, AIMessageChunk
from langchain_core.tools import StructuredTool

from sqlalchemy.orm import Session

from db.models import Conversation, ChatMessage
from llm import BaseLLM, CANNBOT
from tools.base_tools import base_tools
from tools.tool_executor import execute_tool


tools: list[StructuredTool] = base_tools
tool_map = {tool.name: tool for tool in tools}

# set_debug(True) # 开启debug

# ==================== 流式 chunk 收集 ====================

def _collect_stream(stream: Iterator[AIMessage]):
    """
    从流式 chunk 中收集完整的文字内容和工具调用。

    流式模式下，tool_calls 分散在多个 chunk 里：
    - 函数名可能分成 "execute" + "_bash" 两个 chunk
    - 参数可能分成 '{"comma' + 'nd": "ls"}' 两个 chunk
    """
    content = ""
    gathered_chunk: AIMessageChunk | None = None
    first_chunk = True

    for chunk in stream:
        # 关键点：用 + 号累加 chunk，LangChain 会自动拼接 content 和 tool_call_chunks
        gathered_chunk = chunk if gathered_chunk is None else gathered_chunk + chunk

        # 累积文字，逐字打印
        if chunk.text:
            if first_chunk:
                print("助手回答: ", end="", flush=True)
                first_chunk = False

            content += chunk.text
            print(chunk.text, end="", flush=True)

    if content:
        print()  # 换行

    return gathered_chunk


# 将对话过程中每一条信息存表，包括system信息、user信息、大模型返回assistant信息、工具调用结果tool信息
def _store_chat_message(
        db: Session,
        conversation: Conversation,
        messages: list[BaseMessage],
        message: BaseMessage
    ):
    # 先将新消息加入消息列表
    messages.append(message)

    chatMessage = ChatMessage(
        conversation_id=conversation.id,
        index=conversation.message_count + 1,
        content=message.text
    )

    if isinstance(message, SystemMessage):
        chatMessage.role="system"
    elif isinstance(message, HumanMessage):
        chatMessage.role="user"
    elif isinstance(message, AIMessage):
        chatMessage.role="assistant"
        chatMessage.tool_calls=[dict(call) for call in (message.tool_calls or []) if isinstance(call, dict)]
    elif isinstance(message, ToolMessage):
        chatMessage.role="tool"
        chatMessage.tool_call_id=message.tool_call_id

    else:
        raise RuntimeError(f"无法识别的message type：{message.__class__.__name__}")

    db.add(chatMessage)
    # conversation中的消息数量+1
    conversation.message_count += 1


def run_agent(user_message: str, db: Session, provider: str = "cannbot", max_iterations: int = 5) -> None:
    system_message = "You are a helpful assistant. Be concise."
    messages: list[BaseMessage] = []

    # 选取provider
    if provider == "cannbot":
        llm: BaseLLM = CANNBOT()
    else:
        llm: BaseLLM = BaseLLM()

    # 绑定tools
    llm_with_tools = llm.get_llm().bind_tools(tools)

    conversation = Conversation()
    db.add(conversation)
    db.flush()

    # 初始化message
    for message in llm.get_default_message(system_message, user_message):
        _store_chat_message(db, conversation, messages, message)

    """运行 Agent，直到模型直接回答，或达到最大循环次数。"""
    # 每轮只有两种结果：模型直接回答，或要求执行一个/多个工具。
    for _ in range(max_iterations):
        # 流式输出，文字回答逐字打印
        response = _collect_stream(llm_with_tools.stream(messages))

        # 必须先保存 assistant 消息，其中包含模型发出的 tool_call id。
        _store_chat_message(db, conversation, messages, response)

        # 没有工具调用，说明模型认为任务已经完成。
        if not response.tool_calls:
            db.commit()
            return

        for tool_call in response.tool_calls:
            tool_name = tool_call["name"]
            tool_args = tool_call["args"]  # 这是一个字典，例如 {"city": "北京", "date": "明天"}

            print(f"   - 工具名称: {tool_name}")
            print(f"   - 参数内容: {tool_args}")

            # 工具执行
            tool_result = execute_tool(tool_name, tool_args, tool_map)

            # 将结果包装进 ToolMessage 并回传
            _store_chat_message(db, conversation, messages, ToolMessage(
                content=str(tool_result),
                tool_call_id=tool_call["id"]
            ))

    # 上限用于防止模型陷入无限工具调用，并不是正常完成条件。
    print("Max iterations reached")
    db.commit()
