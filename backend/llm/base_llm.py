# 获取大模型基类
import os

from dotenv import load_dotenv
from langchain_core.messages import HumanMessage, SystemMessage, BaseMessage
from langchain_openai import ChatOpenAI

class BaseLLM:
    def _load_env(self) -> None:
        load_dotenv() # 加载 .env 文件中的环境变量

        if not os.getenv("OPENAI_API_KEY"):
            raise RuntimeError("缺少OPENAI_API_KEY")

        if not os.getenv("OPENAI_BASE_URL"):
            raise RuntimeError("缺少OPENAI_BASE_URL")

    def get_llm(self, temperature : int = 0.3, max_tokens : int = 1000) -> ChatOpenAI:
        self._load_env()

        return ChatOpenAI(
            model=os.environ.get("OPENAI_MODEL", "gpt-4o-mini"),
            use_responses_api=True,             # 显式启用 Responses 接口
            output_version="responses/v1",      # 指定使用新版响应数据结构解析
            temperature=temperature,           # 生成温度
            max_tokens=max_tokens            # 最大输出 token 数
        )

    def get_default_message(self, system_message : str, user_message : str) -> list[BaseMessage]:
        return [
            SystemMessage(content=system_message),
            HumanMessage(content=user_message),
        ]
