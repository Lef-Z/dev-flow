# Agent核心运行文件
import asyncio
import json
import logging

from collections.abc import AsyncGenerator
from datetime import datetime, timezone

from langchain_core.globals import set_debug
from langchain_core.messages import BaseMessage, SystemMessage, HumanMessage, AIMessage, ToolMessage, AIMessageChunk
from langchain_core.messages import _message_from_dict

from sqlalchemy.orm import Session

from agents.agent import agents_map
from db.models import ChatMessage, DEFAULT_CONVERSATION_TITLE
from llm import BaseLLM, get_llm
from schemas.chat import ConversationStatus, ToolCallSchema
from schemas.exceptions import ConversationStatusError, InvalidAgentError
from schemas.stream import (
    ContentDeltaEvent, DoneEvent, ChatStreamEvent, MessageEndEvent, MessageStartEvent,
    ToolCallEvent, ToolResultEvent, UserMessageEvent,
)
from services.conversation import ConversationMeta, build_context_messages, stable_invalid_tool_call_id
from tools.tool_executor import ToolStatus, execute_tool


logger = logging.getLogger(__name__)


TOKEN_COMPACT_THRESHOLD = 100000    # 触发上下文压缩token数阈值
MESSAGE_COMPACT_THRESHOLD = 50      # 触发上下文压缩消息数阈值
KEEP_RECENT = 6 # 保留最近的N条消息不压缩


def get_total_tokens(ai_message: AIMessage | None) -> int:
    if not ai_message:
        return 0    # 没有AIMessage类型说明还没有大模型调用，当前上下文token视为0

    if not ai_message.usage_metadata:
        logger.warning("AI返回信息没有包含usage_metadata，无法获取token数")  # 后续可以考虑其他方式预估token数量
        return 0

    return ai_message.usage_metadata["total_tokens"]


def _format_single_message(message: BaseMessage) -> str:
    if isinstance(message, AIMessage):
        lines = [f"[assistant]: {message.text}"]

        for tool_call in message.tool_calls:
            lines.append(f"tool_call(tool_call_id={tool_call['id']}): {tool_call['name']}(" + ", ".join(f"{key}={value}" for key, value in tool_call['args'].items()) + ")")

        return "\n".join(lines) + "\n"

    if isinstance(message, ToolMessage):
        return f"[tool](tool_call_id={message.tool_call_id}): {message.text}\n"

    return f"[{message.type}]: {message.text}\n"


async def compact_messages(db: Session, conversation_meta: ConversationMeta, llm: BaseLLM) -> tuple[bool, str]:
    """把较旧的对话压成摘要，同时保留 system 指令和最近交互。"""
    conversation = conversation_meta.conversation

    # 已压缩过的对话在新的AIMessage加入之前不允许重复压缩
    if conversation.recent_compact:
        return False, "近期已压缩过，请勿重复压缩"

    # 压缩范围只认数据库里真实存在的行：内存消息列表可能包含 summary
    # 合成的摘要消息，它没有对应的数据库行，不能参与行数计算。
    db_messages = (
        db.query(ChatMessage)
        .filter(
            ChatMessage.conversation_id == conversation.id,
            ChatMessage.in_context == True,
            ChatMessage.index > 0   # 滤除最前面的system指令
        )
        .order_by(ChatMessage.index)
        .all()
    )
    if not db_messages:
        return False, "没有可压缩的消息"

    messages = [_message_from_dict(chat_message.payload) for chat_message in db_messages]
    messages_len = len(messages)
    logger.info("[Compact] %s 条消息 → 压缩中...", messages_len)

    # 如果消息数量在小于KEEP_RECENT的情况下就触发压缩了，则只保留最近一条
    keep = KEEP_RECENT if messages_len > KEEP_RECENT else 1
    # 把tool执行和前面带有tool_calls的AIMessage一起保留
    while keep < messages_len and isinstance(messages[-keep], ToolMessage):
        keep += 1

    # 如果除了system_msg之外的消息都在保留范围内，则所有消息都当做旧消息进行压缩
    if keep < messages_len:
        old_db_messages = db_messages[:-keep]
        old_messages = messages[:-keep]
        recent_messages = messages[-keep:]
    else:
        old_db_messages = db_messages
        old_messages = messages
        recent_messages = []

    # 拼接待压缩信息
    old_text = "<messages_to_compress>\n"
    # 上一轮的摘要不是数据库行，只作为文本并入本轮压缩
    if conversation.context_summary:
        old_text += conversation.context_summary + "\n"
    for message in old_messages:
        old_text += _format_single_message(message)
    old_text += "</messages_to_compress>"

    # 压缩本身也是一次 LLM 调用：用更短的摘要换取后续轮次的空间。
    agent = agents_map.get(conversation.agent_name)
    if not agent:
        raise InvalidAgentError(conversation.agent_name)

    # 摘要要求高密度、字面精确，输出不应过长，单独给一个较小的上限。
    # get_llm 内部是同步的配置读取 / token 刷新 / 浏览器授权，放进线程池避免阻塞事件循环
    summary = (await asyncio.to_thread(llm.get_llm, max_tokens=2048).ainvoke([
        SystemMessage(content=agent.compact_prompt),
        HumanMessage(content=old_text)
    ])).text
    logger.info("[Compact] %s 条旧消息 → 1 条摘要 (保留最近 %s 条)", len(old_messages), len(recent_messages))

    # system 指令不能被摘要改写；近期消息保留原文以维持当前任务细节。
    # 与 get_session_history 走同一个组装函数，保证压缩当轮和后续轮次给模型的消息结构一致
    conversation_meta.messages = build_context_messages(
        [conversation_meta.messages[0], *recent_messages],
        summary,
    )

    # 只标记本次真正压缩掉的行
    for chat_message in old_db_messages:
        chat_message.in_context = False

    conversation.recent_compact = True
    conversation.context_summary = summary

    db.commit()
    return True, "已成功压缩"


async def run_agent(
        db: Session,
        user_message: str | None,
        conversation_meta: ConversationMeta,
        provider: str = "cannbot",
        max_iterations: int = 20,
        debug: bool = False
    ) -> AsyncGenerator[ChatStreamEvent, None]:
    """运行 Agent，边执行边产出流式事件，直到模型直接回答，或达到最大循环次数。

    事件同时服务于流式接口（SSE 逐帧推送）和非流式接口（收集后一次性返回），
    保证两条路径的行为完全一致。每条消息都是先落库再产出事件，
    这样事件携带的 index 与数据库中的真实序号严格对应。
    """
    # 是否开启debug
    if debug:
        set_debug(True)

    if conversation_meta.conversation.status != ConversationStatus.ACTIVE:
        raise ConversationStatusError("会话状态非active，不可新增消息")

    agent = agents_map.get(conversation_meta.conversation.agent_name)
    if not agent:
        raise InvalidAgentError(conversation_meta.conversation.agent_name)

    # 加入最新用户输入
    if user_message:
        conversation_meta.add_new_message(db, HumanMessage(content=user_message))
        # 用户消息落库后立即推送：前端用它把本地乐观气泡替换成带真实 index 的服务端消息，
        # 后续 AI 消息按 index 排序时才能落在正确的位置
        user_chat_message = conversation_meta.new_chat_messages[-1]
        yield UserMessageEvent(
            index=user_chat_message.index,
            content=user_message,
            created_at=user_chat_message.created_at,
        )
        # 会话标题默认取第一条用户输入：新建会话时只有system指令，没有可用作标题的文本
        if conversation_meta.conversation.title == DEFAULT_CONVERSATION_TITLE:
            conversation_meta.conversation.title = user_message[:300]

    # 如果最后一条message是AI返回的消息，没有其他新增消息，则直接返回
    if isinstance(conversation_meta.messages[-1], AIMessage):
        yield DoneEvent(status=conversation_meta.conversation.status, finish_reason="completed")
        return

    tokens = get_total_tokens(next((x for x in reversed(conversation_meta.messages) if isinstance(x, AIMessage)), None))

    # 选取provider
    llm = get_llm(provider)

    # 绑定tools
    # get_llm() 内部是同步的配置读取 / token 刷新 / 浏览器授权，放进线程池避免阻塞事件循环
    llm_with_tools = (await asyncio.to_thread(llm.get_llm)).bind_tools(list(agent.tool_map.values()))

    """运行 Agent，直到模型直接回答，或达到最大循环次数。"""
    # 每轮只有两种结果：模型直接回答，或要求执行一个/多个工具。
    for _ in range(max_iterations):
        # 两个要求只要达到一个就触发上下文压缩
        if tokens > TOKEN_COMPACT_THRESHOLD or len(conversation_meta.messages) > MESSAGE_COMPACT_THRESHOLD:
            await compact_messages(db, conversation_meta, llm)

        # 本轮新生成的 AI 消息在会话中的序号：此时还没有落库，但序号已经确定
        ai_index = conversation_meta.conversation.message_count
        # 先告知前端「有一条新的 AI 消息」，让它提前创建空气泡；随后到达的文字片段填充进去
        yield MessageStartEvent(index=ai_index, created_at=datetime.now(timezone.utc))

        # 流式输出，文字回答逐字打印，同时把片段推给前端做打字机效果。
        # 直接在生成器里迭代 chunk，每一段文字都能立即 yield 给调用方，无需额外的队列中转
        response: AIMessageChunk | None = None
        first_chunk = True
        async for chunk in llm_with_tools.astream(conversation_meta.messages):
            # 关键点：用 + 号累加 chunk，LangChain 会自动拼接 content 和 tool_call_chunks
            response = chunk if response is None else response + chunk

            if chunk.text:
                if first_chunk:
                    print("助手回答: ", end="", flush=True)
                    first_chunk = False
                print(chunk.text, end="", flush=True)
                yield ContentDeltaEvent(index=ai_index, delta=chunk.text)

        print()  # 换行

        if not response:
            raise RuntimeError("大模型返回为空，请检查")

        # 必须先保存 assistant 消息，其中包含模型发出的 tool_call_id。
        conversation_meta.add_new_message(db, response)
        # AI 消息已落库：用最终完整文本通知前端，校正打字机动画期间的显示内容
        yield MessageEndEvent(index=ai_index, content=response.text)
        # 有新增的AIMessage，允许再被压缩
        conversation_meta.conversation.recent_compact = False
        # 更新token数
        tokens = get_total_tokens(response)

        # 工具调用参数非法（如JSON被截断）时不会进入tool_calls。
        # 无论是否同时存在合法调用，都需要把错误回传给模型：否则模型不知道这些调用
        # 已经失败，且下一轮请求会缺少这些tool_call对应的结果，严格的接口会直接报错
        if response.invalid_tool_calls:
            logger.warning("检测到 %s 个非法工具调用", len(response.invalid_tool_calls))
            # 刚写入的AIMessage在会话中的index，用于给无id的非法调用生成稳定的合成id。
            # 直接取持久化记录上的index，避免依赖message_count的推算
            ai_index = conversation_meta.new_chat_messages[-1].index
            for ordinal, invalid_tool_call in enumerate(response.invalid_tool_calls):
                error_detail = invalid_tool_call.get("error") or "工具调用参数无法解析"
                logger.warning("非法工具调用: %s | %s", invalid_tool_call.get("name"), error_detail)
                invalid_id = invalid_tool_call.get("id") or stable_invalid_tool_call_id(ai_index, ordinal)
                conversation_meta.add_new_message(db, ToolMessage(
                    content=f"Error: 工具调用参数无法解析，请重新发起这次工具调用。原因：{error_detail}",
                    tool_call_id=invalid_id,
                    status="error"
                ))
                # 非法调用同样以工具事件的形式告知前端：卡片直接呈现失败状态和错误原因
                raw_args = invalid_tool_call.get("args")
                try:
                    args = json.loads(raw_args, strict=False)
                except (json.JSONDecodeError, TypeError):
                    args = {}
                yield ToolResultEvent(
                    index=ai_index,
                    tool_call=ToolCallSchema(
                        id=invalid_id,
                        name=invalid_tool_call.get("name") or "",
                        args=args if isinstance(args, dict) else {},
                        status="error",
                        tool_result=error_detail,
                    ),
                )

        # 没有合法工具调用：存在非法调用时继续下一轮让模型重试，否则说明任务已完成
        if not response.tool_calls:
            if response.invalid_tool_calls:
                continue

            db.commit()
            yield DoneEvent(status=conversation_meta.conversation.status, finish_reason="completed")
            return

        pending = False

        for tool_call in response.tool_calls:
            # 工具卡片先于执行结果出现：read/grep/glob 在大目录下可能执行数秒，期间显示「执行中」。
            # status 用 running 而不是 pending：pending 专指「等待用户确认」，两者在前端的展示不同
            yield ToolCallEvent(
                index=ai_index,
                tool_call=ToolCallSchema(
                    id=tool_call["id"],
                    name=tool_call["name"],
                    args=tool_call["args"],
                    status="running",
                ),
            )

            # 工具执行
            tool_status, tool_result = await execute_tool(
                tool_call["name"], tool_call["args"], agent.tool_map, conversation_meta.conversation.workspace
            )

            if tool_status == ToolStatus.PENDING:
                pending = True
                # 需要用户确认：会话转入 pending，卡片上的「同意 / 拒绝」按钮由前端据此状态渲染
                yield ToolResultEvent(
                    index=ai_index,
                    tool_call=ToolCallSchema(
                        id=tool_call["id"],
                        name=tool_call["name"],
                        args=tool_call["args"],
                        status="pending",
                    ),
                )
                continue

            # 将结果包装进 ToolMessage 并回传
            tool_status_value = "error" if tool_status == ToolStatus.BLOCKED else "success"
            conversation_meta.add_new_message(db, ToolMessage(
                content=str(tool_result),
                tool_call_id=tool_call["id"],
                status=tool_status_value
            ))
            # 自动执行的工具（read/grep/glob）执行完毕，立即把结果推给前端更新卡片
            yield ToolResultEvent(
                index=ai_index,
                tool_call=ToolCallSchema(
                    id=tool_call["id"],
                    name=tool_call["name"],
                    args=tool_call["args"],
                    status=tool_status_value,
                    tool_result=str(tool_result),
                ),
            )

        if pending:
            conversation_meta.conversation.status = ConversationStatus.PENDING
            db.commit()
            yield DoneEvent(status=ConversationStatus.PENDING, finish_reason="pending")
            return

        # 本轮的全部工具都已处理完且没有待确认项：在此建立事务边界。
        # 之后模型生成总结时若被中断，回滚只会撤销这一段未完成的 AI 回复，
        # 而已经执行完的工具调用及其结果会被保留，避免模型下次重复执行同一操作。
        # 注意提交点必须放在 pending 判断之后：有工具待确认时，会话状态尚未确定，
        # 提前提交会让其他请求看到「有 tool_calls 但会话状态正常」的中间态
        db.commit()

    # 上限用于防止模型陷入无限工具调用，并不是正常完成条件。
    logger.warning("Max iterations reached")
    db.commit()
    yield DoneEvent(status=conversation_meta.conversation.status, finish_reason="max_iterations")
