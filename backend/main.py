import sys

from agent.agent_core import run_agent
from db.session import Base, engine, SessionLocal
from db import models   # 必须有这一步！即使代码中不直接使用 models，也要导入以触发类注册

if __name__ == "__main__":
    # 将命令行中引号后的全部文本合并为一个任务。
    task = " ".join(sys.argv[1:]) if len(sys.argv) > 1 else "Hello"

    # 创建表
    Base.metadata.create_all(engine)

    with SessionLocal() as db:
        run_agent(user_message=task, db=db)
