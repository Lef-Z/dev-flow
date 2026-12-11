from collections.abc import Generator
from pathlib import Path

from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

# backend/ 目录的绝对路径，保证不受启动时工作目录的影响
BACKEND_DIR = Path(__file__).resolve().parent.parent

# 1. 定义数据模型（对应数据库中的 users 表）
class Base(DeclarativeBase):
    pass

# 2. 连接数据库并建表: 如果当前目录下没有 mydb.db，会自动创建它
engine = create_engine(f"sqlite:///{BACKEND_DIR / 'mydb.db'}")  # 调试时配echo=True
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)

# fastapi接口需要使用
def get_db() -> Generator[Session, None, None]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
