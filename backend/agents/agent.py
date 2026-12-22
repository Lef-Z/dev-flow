# agent定义层：只依赖prompts和tools，不得import services或agent_core。
# agent_core依赖services，而services又需要本模块的agents_map；若本模块反向引用二者，
# 会形成agents.agent → services → agents.agent的模块级循环，import顺序一旦变化即报错。
from dataclasses import dataclass
from langchain_core.tools import BaseTool

from agents.prompts import CODING_AGENT_SYSTEM_PROMPT, CONTEXT_COMPACT_PROMPT
from tools.base_tools import base_tools

@dataclass
class Agent():
    name: str                       # agent名称
    system_prompt: str              # 系统提示词
    tool_map: dict[str, BaseTool]   # 可用工具map
    compact_prompt: str             # 压缩提示词
    # TODO skills

base_agent = Agent(
    name="base",
    system_prompt=CODING_AGENT_SYSTEM_PROMPT,
    tool_map={tool.name: tool for tool in base_tools},
    compact_prompt=CONTEXT_COMPACT_PROMPT,
)

agents_map = {
    base_agent.name: base_agent
}
