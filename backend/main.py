import sys
from agent.agent_core import run_agent

if __name__ == "__main__":
    # 将命令行中引号后的全部文本合并为一个任务。
    task = " ".join(sys.argv[1:]) if len(sys.argv) > 1 else "Hello"
    run_agent(task, "cannbot")
