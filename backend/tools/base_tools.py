# 基础工具定义
import glob as glob_module
import locale
import os
import subprocess

from langchain_core.tools import tool, BaseTool


def _decode_output(data: bytes) -> str:
    """命令输出编码不固定：优先按 UTF-8 解码，失败时回退到系统本地编码（如中文 Windows 的 GBK）。"""
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return data.decode(locale.getpreferredencoding(False), errors="replace")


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
    """Search files for pattern"""
    try:
        result = subprocess.run(
            f"grep -rn '{pattern}' {path}",
            shell=True,
            capture_output=True,
            timeout=30,
        )
        output = _decode_output(result.stdout)
        return output if output else "No matches found"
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
        return _decode_output(result.stdout) + _decode_output(result.stderr)
    except subprocess.TimeoutExpired:
        return "Error: 命令执行超时（30秒）"
    except Exception as e:
        return f"Error: {str(e)}"

base_tools: list[BaseTool] = [read, write, edit, grep, glob, bash]
