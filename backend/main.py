import argparse

from agent.agent_core import run_agent
from db.session import Base, engine, SessionLocal
from db import models   # 必须有这一步！即使代码中不直接使用 models，也要导入以触发类注册

if __name__ == "__main__":
    # 创建表
    Base.metadata.create_all(engine)

    # 1. 创建解析器
    parser = argparse.ArgumentParser(description="这是一个简易AI Agent实现脚本")

    # 2. 添加参数规则
    # 位置参数（必填，按顺序传入）
    parser.add_argument("query", type=str, help="需要让AI Agent帮助的问题")

    # 可选参数（通过 - 或 -- 指定，可设置默认值和自动类型转换）
    parser.add_argument("-s", "--session", type=str, help="接续的对话id，如果是新对话则不填")
    parser.add_argument("-p", "--provider", type=str, default="cannbot", help="大模型提供商")
    parser.add_argument("-i", "--max_iterations", type=int, default=5, help="核心循环最大轮次，默认为5")

    # 布尔开关参数（只要出现该参数，值就为 True）
    parser.add_argument("-d", "--debug", action="store_true", help="是否开启debug")

    # 3. 解析参数
    args = parser.parse_args()

    # 4. 在代码中使用
    with SessionLocal() as db:
        conversation_id = run_agent(
            db=db,
            user_message=args.query,
            conversation_id_str=args.session,
            provider=args.provider,
            max_iterations=args.max_iterations,
            debug=args.debug
        )

    print(f"任务结束，继续输入请使用 --session {conversation_id}")
