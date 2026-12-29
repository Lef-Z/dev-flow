from enum import Enum
from typing import Any

from sqlalchemy import String
from sqlalchemy.types import TypeDecorator


class StringEnum(TypeDecorator):
    """把 str 枚举按「值」存为普通字符串列，读取时还原为枚举。

    用途：让 ORM 字段的类型标注可以是 Mapped[SomeEnum]，赋值和比较都直接用枚举成员，
    不再需要在使用处反复 str(x) / SomeEnum(x)，也不会触发 Pylance 的类型告警。

    与 SQLAlchemy 内置 Enum 的区别：
    - 内置 Enum 默认按枚举「名」存储（ACTIVE），这里固定按「值」存储（active），
      数据库中的内容和沿用 String 列时完全一致，现有数据无需迁移；
    - SQLite 上内置 Enum 也不会生成 CHECK 约束，所以两者在数据库层面的校验能力相同。
    """

    impl = String
    cache_ok = True

    def __init__(self, enum_cls: type[Enum], length: int = 80) -> None:
        super().__init__(length)
        self.enum_cls = enum_cls

    def process_bind_param(self, value: Any, dialect: Any) -> Any:
        # 写入数据库：枚举取 value。只接受枚举成员，拒绝裸字符串：
        # 字段已标注为 Mapped[SomeEnum]，裸字符串本身就是类型错误，
        # 若在此静默放行，错误会推迟到从数据库重新加载时才暴露
        if value is None:
            return None
        if not isinstance(value, self.enum_cls):
            raise ValueError(f"{self.enum_cls.__name__} 列只接受枚举成员，收到 {value!r}")
        return value.value

    def process_result_value(self, value: Any, dialect: Any) -> Any:
        # 读取：把字符串还原为枚举成员。数据库中存在非法值时抛 ValueError，
        # 比静默返回字符串更安全：错误会在读取时立刻暴露，而不是流向接口层后才出错
        if value is None:
            return None
        return self.enum_cls(value)
