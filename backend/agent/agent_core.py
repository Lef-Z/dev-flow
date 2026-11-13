import os
import subprocess

from llm.cannbot import get_llm
from dotenv import load_dotenv
# from langchain_core.globals import set_debug
from langchain_core.messages import HumanMessage, SystemMessage, ToolMessage
from langchain_core.tools import tool
from langchain_openai import ChatOpenAI

# 定义工具
@tool
def execute_bash(command: str):
    """Execute a bash command"""
    result = subprocess.run(command, shell=True, capture_output=True, text=True)
    return result.stdout + result.stderr

@tool
def read_file(path: str):
    """Read a file"""
    with open(path, "r") as f:
        return f.read()

@tool
def write_file(path: str, content: str):
    """Write to a file"""
    with open(path, "w") as f:
        f.write(content)
    return f"Wrote to {path}"

tools = [execute_bash, read_file, write_file]
tool_map = {tool.name: tool for tool in tools}

# set_debug(True) # 开启debug


def run_agent(user_message, provider="cannbot", max_iterations=5):
    if provider == "cannbot":
        llm = get_llm()
    else:
        load_dotenv() # 加载 .env 文件中的环境变量

        if not os.getenv("OPENAI_API_KEY"):
            raise RuntimeError("缺少OPENAI_API_KEY")

        if not os.getenv("OPENAI_BASE_URL"):
            raise RuntimeError("缺少OPENAI_BASE_URL")

        # 初始化 ChatOpenAI
        llm = ChatOpenAI(
            model="saiyan-max",
            use_responses_api=True,             # 显式启用 Responses 接口
            output_version="responses/v1",      # 指定使用新版响应数据结构解析
            temperature=0.3,           # 生成温度
            max_tokens=1000            # 最大输出 token 数
        )

    llm_with_tools = llm.bind_tools(tools)

    messages = [
        SystemMessage(content="You are a helpful assistant. Be concise."),
        HumanMessage(content=user_message),
    ]

    """运行 Agent，直到模型直接回答，或达到最大循环次数。"""
    # 每轮只有两种结果：模型直接回答，或要求执行一个/多个工具。
    for _ in range(max_iterations):
        response = llm_with_tools.invoke(messages)

        # 必须先保存 assistant 消息，其中包含模型发出的 tool_call id。
        messages.append(response)

        # 没有工具调用，说明模型认为任务已经完成。
        if not response.tool_calls:
            print("\n--- Agent 最终回复 ---")
            print(response.text)
            return

        for tool_call in response.tool_calls:
            tool_name = tool_call["name"]
            tool_args = tool_call["args"]  # 这是一个字典，例如 {"city": "北京", "date": "明天"}

            print(f"   - 工具名称: {tool_name}")
            print(f"   - 参数内容: {tool_args}")

            # 从映射字典中安全获取工具
            selected_tool = tool_map.get(tool_name)

            if selected_tool:
                # 直接将大模型解析出的字典参数传给工具进行调用
                # LangChain 的 tool.invoke() 会自动将字典解包并匹配对应的形参
                tool_result = selected_tool.invoke(tool_args)
            else:
                tool_result = f"Error: Tool {tool_name} not found."

            # 将结果包装进 ToolMessage 并回传
            messages.append(ToolMessage(
                content=str(tool_result),
                tool_call_id=tool_call["id"]
            ))

    # 上限用于防止模型陷入无限工具调用，并不是正常完成条件。
    print("Max iterations reached")
