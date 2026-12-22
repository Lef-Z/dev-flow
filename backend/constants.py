from enum import Enum


class ConversationStatus(str, Enum):
    """会话生命周期状态。DELETED 为软删除：记录仍保留在库中，但对所有接口不可见。"""

    ACTIVE = "active"
    PENDING = "pending"    # 等待用户确认工具调用
    ERROR = "error"
    DELETED = "deleted"
