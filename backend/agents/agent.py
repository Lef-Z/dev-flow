from dataclasses import dataclass
from langchain_core.tools import BaseTool

from tools.base_tools import base_tools

@dataclass
class Agent():
    name: str                       # agent名称
    system_prompt: str              # 系统提示词
    tool_map: dict[str, BaseTool]   # 可用工具map
    # TODO skills

base_agent = Agent("base", "You are a helpful assistant. Be concise.", {tool.name: tool for tool in base_tools})

agents_map = {
    base_agent.name: base_agent
}
