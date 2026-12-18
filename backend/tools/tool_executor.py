# 工具执行统一入口
import logging
import re
import tempfile
import uuid

from collections.abc import Callable
from enum import Enum
from pathlib import Path

from langchain_core.tools import BaseTool
from typing import Any

from utils.workspace import resolve_workspace_path, is_path_within


logger = logging.getLogger(__name__)

auto_approved_tools = ["read", "grep", "glob"]

class ToolStatus(Enum):
    BLOCKED = 0
    PENDING = 1
    RELEASE = 2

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
    # cmd.exe 下的危险命令（Windows 无 Git Bash 时 shell 会回退到 cmd）
    r"\bdiskpart\b",
    r"\bbcdedit\b",
    r"\breg\s+delete\b",
    r"\bnet\s+user\b",
    r"\b(rd|rmdir)\s+.*(/[sq]\s*)+",
    r"\bdel\s+.*(/[fs]\s*)+",
    r"\b(rm|del)\s+.*\\Windows\\",
    r"\bformat\s+[a-zA-Z]:",
]


def _is_dangerous(command):
    for pattern in DANGEROUS_PATTERNS:
        if re.search(pattern, command):
            return True, pattern
    return False, None


# --- 防线 2: 输出截断 ---

# 单次工具输出进入上下文的字符上限（约 7.5k token）。太低会让普通代码文件被截断、迫使模型反复读临时文件；
# 太高则一次大输出就可能占掉大量上下文窗口。30000 与主流 coding agent 的量级一致，约占 100k 压缩阈值的 7.5%
MAX_OUTPUT_LENGTH = 30000
# 截断前的完整输出落盘位置。放在系统临时目录而不是工作目录：避免污染用户项目、被 git 看到或被 glob/grep 搜到
TRUNCATED_OUTPUT_DIR = Path(tempfile.gettempdir()) / "dev-flow"


def _save_full_output(tool_name: str, text: str) -> Path:
    """把截断前的完整输出写入临时文件，返回文件路径。"""
    TRUNCATED_OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    target = TRUNCATED_OUTPUT_DIR / f"{tool_name}_{uuid.uuid4().hex}.txt"
    target.write_text(text, encoding="utf-8")
    return target


def _truncate_output(tool_name: str, text: str):
    if len(text) <= MAX_OUTPUT_LENGTH:
        return text
    # 中间内容对模型可能仍然有价值（例如 read 大文件、grep 大量匹配），落盘保留完整内容供按需读取
    full_output_path = _save_full_output(tool_name, text)
    half = MAX_OUTPUT_LENGTH // 2
    return (
        text[:half]
        + f"\n\n... [已截断，原始 {len(text)} 字符，完整输出已保存到 {full_output_path}，可用 read 工具查看] ...\n\n"
        + text[-half:]
    )


# --- Hook 管道 ---


# 需要限制写入范围的结构化路径工具：路径是明确的参数，可以可靠地做边界检查。
# bash 的路径藏在命令文本里无法可靠解析，依赖黑名单 + 用户确认两道防线
WRITE_TOOLS = {"write", "edit"}


def hook_blacklist(tool_name: str, args: dict[str, Any], workspace: str) -> tuple[bool, str]:
    if tool_name == "bash":
        dangerous, pattern = _is_dangerous(args.get("command", ""))
        if dangerous:
            return True, f"🚫 命令被拦截（匹配: {pattern}）"
    elif tool_name in WRITE_TOOLS:
        target = resolve_workspace_path(workspace, args.get("path", ""))
        if not is_path_within(workspace, target):
            return True, f"🚫 禁止写入工作目录之外的路径：{target}"
    return False, ""


def hook_truncate(tool_name: str, result: str) -> str:
    return _truncate_output(tool_name, result)


before_hooks: list[Callable[[str, dict[str, Any], str], tuple[bool, str]]] = [hook_blacklist]
after_hooks: list[Callable[[str, str], str]] = [hook_truncate]


# --- 防线 3: 用户确认 ---

def _need_confirm(tool_name: str, args: dict[str, Any]) -> tuple[bool, str]:
    if tool_name in auto_approved_tools:
        return False, ""
    return True, "待用户确认"


async def execute_tool(
        tool_name: str,
        args: dict[str, Any],
        tool_map: dict[str, BaseTool],
        workspace: str,
        confirmed: bool = False
    ) -> tuple[ToolStatus, str]:

    """通用工具执行: before hooks → 确认 → 执行 → after hooks"""
    # before hook 在副作用发生前始终执行：确认路径的参数来自数据库中的持久化记录，
    # 不是首次校验时的那份对象，重复校验可避免参数被修改后绕过黑名单。
    for hook in before_hooks:
        blocked, msg = hook(tool_name, args, workspace)
        if blocked:
            logger.warning("%s", msg)
            return ToolStatus.BLOCKED, msg

    # 已被用户确认的工具操作可以跳过确认判断
    if not confirmed:
        need_confirm, reason = _need_confirm(tool_name, args)
        if need_confirm:
            return ToolStatus.PENDING, reason

    logger.info("工具执行: %s %s", tool_name, args)
    
    # 从映射字典中安全获取工具
    selected_tool = tool_map.get(tool_name)
    status = ToolStatus.RELEASE

    if selected_tool:
        # 直接将大模型解析出的字典参数传给工具进行调用
        # workspace 标注为 InjectedToolArg，不会进入模型可见的 schema，
        # 只能由这里注入，模型无法通过伪造参数绕过工作目录限制
        # 入参类型由 LangChain 在 ainvoke 入口做 Pydantic 校验，模型传入无法转换的值（如 timeout="abc"）时
        # 会抛出异常而非返回错误字符串。这里统一捕获转为 BLOCKED 结果回传给模型，
        # 避免一次格式错误的工具调用直接中断整个 agent 循环
        try:
            result = await selected_tool.ainvoke({**args, "workspace": workspace})
        except Exception as e:
            result = f"Error: 工具调用失败：{e}"
            status = ToolStatus.BLOCKED
    else:
        result = f"Error: Tool {tool_name} not found."
        status = ToolStatus.BLOCKED

    # after hook 处理所有即将回传给模型的结果（包括错误结果），例如截断过长输出：
    # 异常信息中包含模型传入的原始值，长度不受我方控制，同样需要经过截断保护
    for hook in after_hooks:
        result = hook(tool_name, result)

    logger.info("执行结果: %s", result)
    return status, result
