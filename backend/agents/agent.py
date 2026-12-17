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
