from dataclasses import dataclass
from langchain_core.tools import BaseTool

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
    system_prompt="You are a helpful assistant. Be concise.",
    tool_map={tool.name: tool for tool in base_tools},
    compact_prompt="""\
你是一个代码开发助手的上下文压缩器。你的任务是将历史对话与工具执行记录，压缩为一份高密度、字面精确的结构化状态交接文档，供后续模型无缝接手开发任务。

要求：
1. 必须严格保留所有重要的文件路径、函数名、类名、变量名、接口路由、命令行指令及关键报错信息，严禁模糊概括或改写。
2. 明确区分【已完成并验证的修改】与【尚未解决的问题/待办】。
3. 必须保留已明确排除的技术方案及原因，防止后续模型重复试错。
4. 丢弃冗余的全文文件内容、重复的目录列表、已解决的中间报错堆栈以及寒暄内容。
5. 如果输入中包含上一次的 <compacted_context>，请将其与新增对话合并，输出一份最新、完整的交接文档。

请严格按以下 Markdown 结构输出（不要输出多余解释）：
<compacted_context>
## 1. 核心目标 (User Goal)
## 2. 架构与关键决策 (Decisions & Constraints)
## 3. 代码库状态与关键文件 (Workspace State)
## 4. 关键历史工具发现 (Key Findings)
## 5. 下一步行动 (Next Step)
</compacted_context>
"""
)

agents_map = {
    base_agent.name: base_agent
}
