# 工具执行统一入口
import re
import sys

from langchain_core.tools import StructuredTool
from typing import Any

AUTO_APPROVE = False

# --- 防线 1: 命令黑名单 ---

DANGEROUS_PATTERNS = [
    r"\brm\s+(-[a-zA-Z]*f[a-zA-Z]*\s+|.*--no-preserve-root)",
    r"\brm\s+(-[a-zA-Z]*r[a-zA-Z]*\s+)?/",
    r"\bmkfs\b",
    r"\bdd\s+.*of\s*=\s*/dev/",
    r">\s*/dev/sd[a-z]",
    r"\bchmod\s+(-R\s+)?777\s+/",
    r":\(\)\s*\{",
    r"\bcurl\b.*\|\s*(ba)?sh",
    r"\bwget\b.*\|\s*(ba)?sh",
    r"\bshutdown\b",
    r"\breboot\b",
]


def _is_dangerous(command):
    for pattern in DANGEROUS_PATTERNS:
        if re.search(pattern, command):
            return True, pattern
    return False, None


# --- 防线 2: 用户确认 ---


def _ask_user_confirmation(tool_name, args):
    if AUTO_APPROVE:
        return True
    print(f"\n┌─ 确认执行 ─────────────────────────────")
    print(f"│ 工具: {tool_name}")
    for key, value in args.items():
        print(f"│ {key}: {str(value)[:200]}")
    print(f"└────────────────────────────────────────")
    while True:
        answer = input("[Y]执行 / [N]跳过 / [Q]终止 > ").strip().lower()
        if answer in ("y", "yes", ""):
            return True
        elif answer in ("n", "no"):
            return False
        elif answer in ("q", "quit"):
            sys.exit(0)


# --- 防线 3: 输出截断 ---

MAX_OUTPUT_LENGTH = 5000


def _truncate_output(text):
    if len(text) <= MAX_OUTPUT_LENGTH:
        return text
    half = MAX_OUTPUT_LENGTH // 2
    return (
        text[:half] + f"\n\n... [已截断，原始 {len(text)} 字符] ...\n\n" + text[-half:]
    )


# --- Hook 管道 ---


def hook_blacklist(tool_name, args):
    if tool_name == "bash":
        dangerous, pattern = _is_dangerous(args.get("command", ""))
        if dangerous:
            return True, f"🚫 命令被拦截（匹配: {pattern}）"
    return False, None


def hook_confirm(tool_name, args):
    if not _ask_user_confirmation(tool_name, args):
        return True, "用户跳过了此操作。"
    return False, None


def hook_truncate(tool_name, result):
    return _truncate_output(result)


before_hooks = [hook_blacklist, hook_confirm]
after_hooks = [hook_truncate]


def execute_tool(tool_name : str, args : dict[str, Any], tool_map : dict[str, StructuredTool]) -> str:
    """通用工具执行: before hooks → 执行 → after hooks"""
    # before hook 可以在副作用发生前阻止调用，例如危险命令或用户拒绝。
    for hook in before_hooks:
        blocked, msg = hook(tool_name, args)
        if blocked:
            print(f"  {msg}")
            return msg

    # 从映射字典中安全获取工具
    selected_tool = tool_map.get(tool_name)

    if selected_tool:
        # 直接将大模型解析出的字典参数传给工具进行调用
        # LangChain 的 tool.invoke() 会自动将字典解包并匹配对应的形参
        result = selected_tool.invoke(args)
    else:
        result = f"Error: Tool {tool_name} not found."

    # after hook 只处理已经产生的结果，例如截断过长输出。
    for hook in after_hooks:
        result = hook(tool_name, result)
    return result
