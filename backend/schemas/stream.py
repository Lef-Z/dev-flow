# /chat/stream 接口的 SSE 事件模型。
#
# 每个事件序列化成单行 JSON 放进 data: 字段，事件类型由 payload 里的 type 字段区分。
# 之所以不用 SSE 的 event: 字段：浏览器原生 EventSource 只支持 GET，而本接口是 POST，
# 前端只能用 fetch + ReadableStream 手写解析，统一走 data: 可以让解析逻辑只处理一种帧格式。

from datetime import datetime
from typing import Literal

from pydantic import BaseModel

from constants import ConversationStatus
from schemas.chat import ToolCallSchema


class UserMessageEvent(BaseModel):
    """用户消息已落库，携带数据库中的真实 index，前端用它替换本地乐观气泡。"""

    type: Literal["user_message"] = "user_message"
    index: int
    content: str
    created_at: datetime


class MessageStartEvent(BaseModel):
    """一条新的 AI 消息开始流式输出。此时消息尚未落库，index 是它在会话中的确定序号。"""

    type: Literal["message_start"] = "message_start"
    index: int
    created_at: datetime


class ContentDeltaEvent(BaseModel):
    """AI 消息的文字片段，前端把它追加到对应气泡上形成打字机效果。"""

    type: Literal["content_delta"] = "content_delta"
    index: int
    delta: str


class MessageEndEvent(BaseModel):
    """一条 AI 消息结束并已落库，携带最终完整文本，前端用它校正打字机动画的显示内容。"""

    type: Literal["message_end"] = "message_end"
    index: int
    content: str


class ToolCallEvent(BaseModel):
    """模型发起了工具调用。参数此时已经完整解析，前端据此渲染工具卡片。"""

    type: Literal["tool_call"] = "tool_call"
    index: int
    tool_call: ToolCallSchema


class ToolResultEvent(BaseModel):
    """单个工具处理完毕：成功、失败，或等待用户确认（status 为 pending）。"""

    type: Literal["tool_result"] = "tool_result"
    index: int
    tool_call: ToolCallSchema


class DoneEvent(BaseModel):
    """本轮对话结束。finish_reason 区分正常完成、等待工具确认、达到最大循环次数和连续非法工具调用。"""

    type: Literal["done"] = "done"
    status: ConversationStatus
    finish_reason: Literal["completed", "pending", "max_iterations", "invalid_tool_calls_limit"]


class ErrorEvent(BaseModel):
    """运行期错误。响应头此时已经发出，无法再改 HTTP 状态码，只能通过事件告知前端。"""

    type: Literal["error"] = "error"
    message: str


# 一条 SSE 帧可能承载的任意事件
ChatStreamEvent = (
    UserMessageEvent
    | MessageStartEvent
    | ContentDeltaEvent
    | MessageEndEvent
    | ToolCallEvent
    | ToolResultEvent
    | DoneEvent
    | ErrorEvent
)
