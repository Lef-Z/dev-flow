import os
import shutil
import sys
from pathlib import Path


# Git Bash 的常见安装位置，从 git.exe 推导失败时按顺序探测
_BASH_CANDIDATES = [
    r"C:\Program Files\Git\bin\bash.exe",
    r"C:\Program Files (x86)\Git\bin\bash.exe",
]

# Windows PowerShell 5.1 随系统自带，不依赖用户是否安装了 pwsh 7
_POWERSHELL_CANDIDATES = [
    r"C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe",
]

# 探测结果在进程生命周期内缓存，避免每次工具调用都做文件系统探测
_shell_cache: tuple[str, list[str], str] | None = None


def _is_wsl_launcher(path: str) -> bool:
    """判断 PATH 中的 bash.exe 是否为 WSL 启动器。

    Windows 自带的 bash.exe（位于 WindowsApps 或 System32 下）会把命令交给 WSL 执行，
    文件系统和工作目录都在 Linux 侧，与 Windows 的工作目录对不上，不能当作 Git Bash 使用。
    """
    normalized = os.path.normcase(os.path.dirname(path))
    endswith = normalized.endswith
    return endswith("windowsapps") or endswith("system32")


def _find_git_bash() -> str | None:
    # 优先从 git.exe 的位置推导：Git\cmd\git.exe -> Git\bin\bash.exe，
    # 这样自定义安装目录也能覆盖，且不依赖 bash 是否被加入 PATH
    git_exe = shutil.which("git")
    candidates: list[str] = []
    if git_exe:
        candidates.append(str(Path(git_exe).parent.parent / "bin" / "bash.exe"))
    candidates.extend(_BASH_CANDIDATES)
    bash_on_path = shutil.which("bash")
    if bash_on_path and not _is_wsl_launcher(bash_on_path):
        candidates.append(bash_on_path)
    for candidate in candidates:
        if os.path.isfile(candidate):
            return candidate
    return None


def _find_powershell() -> str | None:
    # 优先 PATH 中的 pwsh/powershell，再探测系统自带路径
    for name in ("pwsh", "powershell"):
        found = shutil.which(name)
        if found:
            return found
    for candidate in _POWERSHELL_CANDIDATES:
        if os.path.isfile(candidate):
            return candidate
    return None


def detect_shell() -> tuple[str, list[str], str]:
    """探测本机可用的 shell，返回 (executable, prefix_args, shell_type)。

    优先级（Windows）：Git Bash > PowerShell > cmd.exe。
    - Git Bash 使用 POSIX 语法，与模型习惯一致，依次从 git.exe 的安装位置、常见安装目录、
      PATH 中查找，并排除 WSL 启动器；
    - PowerShell 是 Windows 自带的现代化 shell，缺少 Git Bash 时优先于 cmd；
    - cmd.exe 是最后的兜底。
    非 Windows 系统固定使用 /bin/bash。
    模型会通过工具描述得知实际使用的 shell 及对应的命令语法。
    """
    global _shell_cache
    if _shell_cache is not None:
        return _shell_cache

    if sys.platform == "win32":
        bash_exe = _find_git_bash()
        if bash_exe:
            _shell_cache = (bash_exe, ["-c"], "bash")
        else:
            powershell_exe = _find_powershell()
            if powershell_exe:
                _shell_cache = (powershell_exe, ["-NoProfile", "-NonInteractive", "-Command"], "powershell")
            else:
                _shell_cache = (os.environ.get("COMSPEC", r"C:\Windows\System32\cmd.exe"), ["/c"], "cmd")
    else:
        _shell_cache = ("/bin/bash", ["-c"], "bash")

    return _shell_cache


def get_shell_name() -> str:
    """返回用于工具描述的 shell 名称，让模型知道当前环境的命令语法。"""
    return detect_shell()[2]
