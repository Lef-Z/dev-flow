import logging

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from api.routes import chat
from db.session import Base, engine
from db import models   # 必须有这一步！即使代码中不直接使用 models，也要导入以触发类注册


# 业务日志统一配置。只配置根记录器的格式和级别，不接管 uvicorn 自己的 logger，
# 这样业务日志和访问日志格式一致，且可以通过环境变量或后续配置调整级别
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)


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
