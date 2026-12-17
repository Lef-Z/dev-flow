from fastapi import HTTPException


class ConversationNotFoundError(HTTPException):
    """指定对话不存在"""

    def __init__(self) -> None:
        super().__init__(status_code=404, detail="未找到指定对话。")


class ConversationStatusError(HTTPException):
    """会话状态与当前操作不匹配"""

    def __init__(self, detail: str) -> None:
        super().__init__(status_code=409, detail=detail)


class ConversationBusyError(HTTPException):
    """同一会话已有请求正在处理中"""

    def __init__(self) -> None:
        super().__init__(status_code=409, detail="该会话正在处理其他请求，请稍后再试。")


class ToolConfirmError(HTTPException):
    """工具确认参数不合法或与当前会话状态冲突"""

    def __init__(self, detail: str) -> None:
        super().__init__(status_code=400, detail=detail)


class InvalidAgentError(HTTPException):
    """agent_name 不在注册表中"""

    def __init__(self, agent_name: str) -> None:
        super().__init__(status_code=400, detail=f"非法agent类型：{agent_name}")


class InvalidWorkspaceError(HTTPException):
    """创建会话时指定的工作目录不存在或不是目录"""

    def __init__(self, workspace: str) -> None:
        super().__init__(status_code=400, detail=f"工作目录不存在或不是目录：{workspace}")


class PathOutsideWorkspaceError(HTTPException):
    """工具试图写入会话工作目录之外的路径"""

    def __init__(self, path: str) -> None:
        super().__init__(status_code=400, detail=f"禁止写入工作目录之外的路径：{path}")
