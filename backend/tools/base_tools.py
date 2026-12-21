# 基础工具定义
import glob as glob_module
import locale
import os
import re
import shutil
import subprocess
import time
from pathlib import Path

from langchain_core.tools import tool, BaseTool, InjectedToolArg
from typing import Annotated

from utils.shell import detect_shell, get_shell_name
from utils.workspace import resolve_workspace_path, is_path_within


# workspace 由 execute_tool 在调用时注入，不会出现在发给模型的工具 schema 中，
# 模型无法通过伪造该参数来绕过工作目录限制
WorkspaceArg = Annotated[str, InjectedToolArg()]


def _decode_bytes(data: bytes) -> str:
    """按未知编码解码字节：优先按 UTF-8 解码，失败时回退到系统本地编码（如中文 Windows 的 GBK）。"""
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return data.decode(locale.getpreferredencoding(False), errors="replace")


# 搜索文件内容、按模式查找文件时跳过的目录，避免遍历版本库、依赖目录等产生大量无用结果
SEARCH_IGNORE_DIRS = {".git", ".hg", ".svn", "node_modules", "__pycache__", ".venv", "venv"}
GREP_TIMEOUT = 30  # 搜索耗时上限（秒），与原 grep 命令的超时保持一致


def _grep_with_system(pattern: str, path: str) -> str | None:
    """用系统 grep 搜索。grep 不可用时返回 None，由调用方回退到纯 Python 实现。"""
    grep_bin = shutil.which("grep")
    if not grep_bin:
        return None

    # 用参数列表调用，不经过 shell，避免命令注入
    # -E 使用扩展正则，尽量与回退实现（Python re）的语法保持一致
    # -H 强制输出文件名，保证与回退实现的 path:line:content 格式一致
    # --exclude-dir 只在递归搜索时有意义，对单个文件无副作用
    command = [grep_bin, "-rnEH", "--color=never", "-I"]
    for dir_name in SEARCH_IGNORE_DIRS:
        command.append(f"--exclude-dir={dir_name}")
    command += [pattern, path]

    try:
        result = subprocess.run(
            command,
            capture_output=True,
            timeout=GREP_TIMEOUT,
        )
    except subprocess.TimeoutExpired:
        return "Error: 搜索超时（30秒），请缩小搜索范围"

    # 退出码：0=有匹配，1=无匹配，其他=出错
    if result.returncode not in (0, 1):
        return f"Error: {_decode_bytes(result.stderr).strip()}"

    output = _decode_bytes(result.stdout)
    return output if output else "No matches found"


def _grep_with_python(pattern: str, path: str) -> str:
    """纯 Python 实现的搜索，用于系统没有 grep 的场景。"""
    try:
        regex = re.compile(pattern)
    except re.error as e:
        return f"Error: invalid regex: {e}"

    deadline = time.monotonic() + GREP_TIMEOUT
    if os.path.isfile(path):
        files = [path]
    else:
        files = []
        for root, dirs, filenames in os.walk(path):
            # 原地修改 dirs，让 os.walk 跳过忽略目录
            dirs[:] = [d for d in dirs if d not in SEARCH_IGNORE_DIRS]
            files.extend(os.path.join(root, name) for name in filenames)

    matches: list[str] = []
    for file_path in files:
        if time.monotonic() > deadline:
            return "Error: 搜索超时（30秒），请缩小搜索范围"
        try:
            with open(file_path, "rb") as f:
                for line_no, raw_line in enumerate(f, start=1):
                    # 含有 \x00 的行视为二进制内容，跳过
                    if b"\x00" in raw_line:
                        continue
                    line = _decode_bytes(raw_line)
                    if regex.search(line):
                        matches.append(f"{file_path}:{line_no}:{line.rstrip()}")
        except OSError:
            continue    # 无法读取的文件（权限、占用等）直接跳过

    return "\n".join(matches) if matches else "No matches found"


DEFAULT_READ_LINES = 200     # 不传 limit 时读取的行数。按典型代码行宽计算，200 行的输出通常不会触发字符截断，
                             # 避免行数提示落在被截掉的中间部分；需要更多内容时由模型用 limit/offset 分段读取
MAX_READ_LINES = 5000        # 单次读取的行数上限，防止一次读入过大文件撑爆上下文


@tool
def read(path: str, offset: int | None = None, limit: int | None = None, workspace: WorkspaceArg = "") -> str:
    """Read file with line numbers. Reads at most limit lines starting from offset (0-based); default 200, max 5000. If the file has more lines, use offset to read the rest."""
    try:
        target = resolve_workspace_path(workspace, path)
        with open(target, "r", encoding="utf-8") as f:
            lines = f.readlines()
        start = max(offset or 0, 0)
        # 不传 limit 时用默认值；传入时钳制到上限，避免模型一次申请过多行
        line_count = DEFAULT_READ_LINES if limit is None else max(min(limit, MAX_READ_LINES), 0)
        end = start + line_count
        output = "".join(
            f"{i + 1:4d} {line}" for i, line in enumerate(lines[start:end], start)
        )
        remaining = len(lines) - end
        if remaining > 0:
            output += f"\n\n... [还有 {remaining} 行未显示，请使用 offset={end} 继续读取] ..."
        return output
    except Exception as e:
        return f"Error: {str(e)}"

@tool
def write(path: str, content: str, workspace: WorkspaceArg = "") -> str:
    """Write content to file"""
    try:
        target = resolve_workspace_path(workspace, path)
        if not is_path_within(workspace, target):
            return f"Error: 禁止写入工作目录之外的路径：{target}"
        os.makedirs(
            target.parent, exist_ok=True
        )
        with open(target, "w", encoding="utf-8") as f:
            f.write(content)
        return f"Successfully wrote to {target}"
    except Exception as e:
        return f"Error: {str(e)}"

@tool
def edit(path: str, old_string: str, new_string: str, workspace: WorkspaceArg = "") -> str:
    """Replace a unique string in file"""
    try:
        target = resolve_workspace_path(workspace, path)
        if not is_path_within(workspace, target):
            return f"Error: 禁止写入工作目录之外的路径：{target}"
        with open(target, "r", encoding="utf-8") as f:
            content = f.read()
        if content.count(old_string) != 1:
            return f"Error: old_string must appear exactly once (found {content.count(old_string)})"
        with open(target, "w", encoding="utf-8") as f:
            f.write(content.replace(old_string, new_string))
        return f"Successfully edited {target}"
    except Exception as e:
        return f"Error: {str(e)}"

@tool
def grep(pattern: str, path: str = ".", workspace: WorkspaceArg = "") -> str:
    """Search file contents for a regular expression (skips .git, node_modules and virtualenv dirs)"""
    target = resolve_workspace_path(workspace, path)
    if not os.path.exists(target):
        return f"Error: path not found: {target}"

    try:
        result = _grep_with_system(pattern, str(target))
        if result is not None:
            return result
        # 系统没有 grep（典型如 Windows），回退到纯 Python 实现
        return _grep_with_python(pattern, str(target))
    except Exception as e:
        return f"Error: {str(e)}"


def _is_in_ignored_dir(file_path: str, workspace: str) -> bool:
    """判断文件是否位于忽略目录内。按相对工作目录的路径判断，避免工作目录自身的路径中恰好含有同名目录而被误排除。"""
    relative_path = os.path.relpath(file_path, workspace or ".")
    return any(part in SEARCH_IGNORE_DIRS for part in Path(relative_path).parts)


@tool
def glob(pattern: str, workspace: WorkspaceArg = "") -> str:
    """Find files by pattern (skips .git, node_modules and virtualenv dirs)"""
    try:
        # pattern 可能含通配符，不能 resolve()；只把相对基准换成工作目录
        full_pattern = os.path.join(workspace, pattern)
        # glob 本身不支持排除目录，在结果上过滤掉位于忽略目录中的文件
        files = sorted(
            file_path
            for file_path in glob_module.glob(full_pattern, recursive=True)
            if not _is_in_ignored_dir(file_path, workspace)
        )
        return "\n".join(files) if files else "No files found"
    except Exception as e:
        return f"Error: {str(e)}"

# 不同 shell 的命令语法差异很大，把实际 shell 和语法提示写进工具描述，
# 让模型在缺少 Git Bash 的 Windows 机器上也能使用正确的命令
_SHELL_SYNTAX_HINTS = {
    "bash": "Use POSIX shell syntax: ls, cat, grep, pipes and && work as usual.",
    "powershell": "Use PowerShell syntax: Get-ChildItem, Get-Content, Select-String; "
                  "pipe with |; use -eq/-ne instead of ==/!=.",
    "cmd": "Use Windows cmd syntax: dir, type, findstr; chain commands with &&.",
}


DEFAULT_BASH_TIMEOUT = 30     # 默认超时（秒），覆盖大部分交互式命令
MAX_BASH_TIMEOUT = 600        # 允许模型申请的最长超时（秒），防止模型申请过长导致会话长时间无响应


BASH_TOOL_DESCRIPTION = (
    f"Run a shell command (the shell is {get_shell_name()}). "
    + _SHELL_SYNTAX_HINTS[get_shell_name()]
    + f" Pass timeout (seconds, max {MAX_BASH_TIMEOUT}) for long-running commands like builds, tests or installs."
)


@tool(description=BASH_TOOL_DESCRIPTION)
def bash(command: str, timeout: int | None = None, workspace: WorkspaceArg = "") -> str:
    # 类型校验由 Pydantic 在工具入参层完成；这里只负责范围：模型可能传入 0、负数或超大值，统一钳制到 [1, MAX_BASH_TIMEOUT]
    try:
        timeout_value = DEFAULT_BASH_TIMEOUT if timeout is None else max(1, min(int(timeout), MAX_BASH_TIMEOUT))
        shell_exe, shell_args, _ = detect_shell()
        result = subprocess.run(
            [shell_exe, *shell_args, command],
            capture_output=True,
            timeout=timeout_value,
            cwd=workspace,
        )
        stdout = _decode_bytes(result.stdout)
        stderr = _decode_bytes(result.stderr)
        sections = [f"[exit code: {result.returncode}]"]
        if stdout:
            sections.append(f"[stdout]\n{stdout.rstrip()}")
        if stderr:
            sections.append(f"[stderr]\n{stderr.rstrip()}")
        if result.returncode != 0:
            sections.append("Error: 命令执行失败，请根据 stderr 检查原因")
        return "\n".join(sections)
    except subprocess.TimeoutExpired:
        return f"Error: 命令执行超时（{timeout_value}秒），可用 timeout 参数申请更长的执行时间"
    except Exception as e:
        return f"Error: {str(e)}"

base_tools: list[BaseTool] = [read, write, edit, grep, glob, bash]
