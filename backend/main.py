import logging

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from api.routes import chat
from db.session import Base, engine
from db import models   # 必须有这一步！即使代码中不直接使用 models，也要导入以触发类注册


# 创建表
Base.metadata.create_all(engine)

# 创建应用实例
app = FastAPI()


# 兜底处理：未预期的异常不再以500+堆栈返回，只记录日志并给出统一错误信息
@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    logging.exception("Unhandled error on %s %s", request.method, request.url.path)
    return JSONResponse(
        status_code=500,
        content={"detail": "服务器内部错误，请查看服务端日志。"}
    )

# 将子路由注册到主应用中
app.include_router(chat.router)
