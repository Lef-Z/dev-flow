from pydantic import BaseModel
from typing import Generic, TypeVar

T = TypeVar("T")

# 1. 定义通用分页响应 Schema（可复用于所有接口）
class PageResponse(BaseModel, Generic[T]):
    total: int       # 总记录数
    page: int        # 当前页码
    size: int        # 每页大小
    pages: int       # 总页数
    items: list[T]   # 当前页数据列表