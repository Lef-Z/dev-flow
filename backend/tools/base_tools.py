# 基础工具定义
import glob as glob_module
import locale
import os
import re
import shutil
import subprocess
import time

from langchain_core.tools import tool, BaseTool


def _decode_bytes(data: bytes) -> str:
    """按未知编码解码字节：优先按 UTF-8 解码，失败时回退到系统本地编码（如中文 Windows 的 GBK）。"""
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return data.decode(locale.getpreferredencoding(False), errors="replace")


# 搜索时跳过的目录，避免遍历版本库、依赖目录等产生大量无用结果
GREP_IGNORE_DIRS = {".git", ".hg", ".svn", "node_modules", "__pycache__", ".venv", "venv"}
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
    for dir_name in GREP_IGNORE_DIRS:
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
            dirs[:] = [d for d in dirs if d not in GREP_IGNORE_DIRS]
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


@tool
def read(path: str, offset: int | None = None, limit: int | None = None) -> str:
    """Read file with line numbers"""
    try:
        with open(path, "r", encoding="utf-8") as f:
            lines = f.readlines()
        start = offset if offset else 0
        end = start + limit if limit else len(lines)
        return "".join(
            f"{i + 1:4d} {line}" for i, line in enumerate(lines[start:end], start)
        )
    except Exception as e:
        return f"Error: {str(e)}"

@tool
def write(path: str, content: str) -> str:
    """Write content to file"""
    try:
        os.makedirs(
            os.path.dirname(path) if os.path.dirname(path) else ".", exist_ok=True
        )
        with open(path, "w", encoding="utf-8") as f:
            f.write(content)
        return f"Successfully wrote to {path}"
    except Exception as e:
        return f"Error: {str(e)}"

@tool
def edit(path: str, old_string: str, new_string: str) -> str:
    """Replace a unique string in file"""
    try:
        with open(path, "r", encoding="utf-8") as f:
            content = f.read()
        if content.count(old_string) != 1:
            return f"Error: old_string must appear exactly once (found {content.count(old_string)})"
        with open(path, "w", encoding="utf-8") as f:
            f.write(content.replace(old_string, new_string))
        return f"Successfully edited {path}"
    except Exception as e:
        return f"Error: {str(e)}"

@tool
def grep(pattern: str, path: str = ".") -> str:
    """Search file contents for a regular expression (skips .git, node_modules and virtualenv dirs)"""
    if not os.path.exists(path):
        return f"Error: path not found: {path}"

    try:
        result = _grep_with_system(pattern, path)
        if result is not None:
            return result
        # 系统没有 grep（典型如 Windows），回退到纯 Python 实现
        return _grep_with_python(pattern, path)
    except Exception as e:
        return f"Error: {str(e)}"

@tool
def glob(pattern: str) -> str:
    """Find files by pattern"""
    try:
        files = sorted(
            glob_module.glob(pattern, recursive=True),
            key=lambda x: os.path.getmtime(x),
            reverse=True,
        )
        return "\n".join(files) if files else "No files found"
    except Exception as e:
        return f"Error: {str(e)}"

@tool
def bash(command: str) -> str:
    """Run shell command"""
    try:
        result = subprocess.run(
            command, shell=True, capture_output=True, timeout=30
        )
        return _decode_bytes(result.stdout) + _decode_bytes(result.stderr)
    except subprocess.TimeoutExpired:
        return "Error: 命令执行超时（30秒）"
    except Exception as e:
        return f"Error: {str(e)}"

base_tools: list[BaseTool] = [read, write, edit, grep, glob, bash]
