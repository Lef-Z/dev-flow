# Agent核心运行文件
from collections.abc import AsyncIterator

from langchain_core.globals import set_debug
from langchain_core.messages import HumanMessage, AIMessage, ToolMessage, AIMessageChunk

from sqlalchemy.orm import Session

from agents.agent import agents_map
from llm import BaseLLM, CANNBOT
from services.conversation import ConversationMeta
from tools.tool_executor import ToolStatus, execute_tool


# ==================== 流式 chunk 收集 ====================

async def _collect_stream(stream: AsyncIterator[AIMessage]) -> AIMessageChunk | None:
    """
    从流式 chunk 中收集完整的文字内容和工具调用。

    流式模式下，tool_calls 分散在多个 chunk 里：
    - 函数名可能分成 "execute" + "_bash" 两个 chunk
    - 参数可能分成 '{"comma' + 'nd": "ls"}' 两个 chunk
    """
    content = ""
    gathered_chunk: AIMessageChunk | None = None
    first_chunk = True

    async for chunk in stream:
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


async def run_agent(
        db: Session,
        user_message: str | None,
        conversation_meta: ConversationMeta,
        provider: str = "cannbot",
        max_iterations: int = 5,
        debug: bool = False
    ) -> None:
    # 是否开启debug
    if debug:
        set_debug(True)

    if conversation_meta.conversation.status != "active":
        raise RuntimeError("会话状态非active，不可新增消息")

    agent = agents_map.get(conversation_meta.conversation.agent_name)
    if not agent:
        raise RuntimeError(f"非法agent类型：{conversation_meta.conversation.agent_name}")

    # 加入最新用户输入
    if user_message:
        conversation_meta.add_new_message(db, HumanMessage(content=user_message))

    # 如果最后一条message是AI返回的消息，没有其他新增消息，则直接返回
    if isinstance(conversation_meta.messages[-1], AIMessage):
        return

    # 选取provider
    if provider == "cannbot":
        llm: BaseLLM = CANNBOT()
    else:
        llm: BaseLLM = BaseLLM()

    # 绑定tools
    llm_with_tools = llm.get_llm().bind_tools(list(agent.tool_map.values()))

    # 部分模型对Message有要求，需要转换
    conversation_meta.messages = llm.trans_messages(conversation_meta.messages)

    """运行 Agent，直到模型直接回答，或达到最大循环次数。"""
    # 每轮只有两种结果：模型直接回答，或要求执行一个/多个工具。
    for _ in range(max_iterations):
        # 流式输出，文字回答逐字打印
        response = await _collect_stream(llm_with_tools.astream(conversation_meta.messages))
        if not response:
            raise RuntimeError("大模型返回为空，请检查")

        # 必须先保存 assistant 消息，其中包含模型发出的 tool_call_id。
        conversation_meta.add_new_message(db, response)

        # 没有工具调用，说明模型认为任务已经完成。
        if not response.tool_calls:
            db.commit()
            return

        pending = False

        for tool_call in response.tool_calls:
            # 工具执行
            tool_status, tool_result = await execute_tool(tool_call["name"], tool_call["args"], agent.tool_map)

            if tool_status == ToolStatus.PENDING:
                pending = True
                continue

            # 将结果包装进 ToolMessage 并回传
            conversation_meta.add_new_message(db, ToolMessage(
                content=str(tool_result),
                tool_call_id=tool_call["id"],
                status="error" if tool_status == ToolStatus.BLOCKED else "success"
            ))

        if pending:
            conversation_meta.conversation.status = "pending"
            db.commit()
            return

    # 上限用于防止模型陷入无限工具调用，并不是正常完成条件。
    print("Max iterations reached")
    db.commit()
    return
