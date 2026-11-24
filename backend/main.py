from fastapi import FastAPI

from api.routes import chat
from db.session import Base, engine
from db import models   # 必须有这一步！即使代码中不直接使用 models，也要导入以触发类注册


# 创建表
Base.metadata.create_all(engine)

# 创建应用实例
app = FastAPI()

# 将子路由注册到主应用中
app.include_router(chat.router)
