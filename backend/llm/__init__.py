from llm.base_llm import BaseLLM
from llm.cannbot import CANNBOT

__all__ = [
    "BaseLLM",
    "CANNBOT",
]

def get_llm(provider: str) -> BaseLLM:
    if provider == "cannbot":
        return CANNBOT()

    return BaseLLM()
