from pathlib import Path


def resolve_workspace_dir(workspace: str) -> Path:
    """校验并规范化会话的工作目录：必须是已存在的目录，返回去掉符号链接的绝对路径。

    解析发生在创建会话时，之后会话中保存的就是这个绝对路径，不再依赖进程的当前目录。
    """
    resolved = Path(workspace).expanduser().resolve()
    if not resolved.is_dir():
        raise NotADirectoryError(workspace)
    return resolved


def resolve_workspace_path(workspace: str, path: str) -> Path:
    """把工具参数中的路径解析为基于会话工作目录的绝对路径。

    相对路径相对于 workspace 而不是进程的当前目录：模型以为在项目里写的文件，
    不能因为启动目录不同而写到别处。resolve() 会跟随符号链接，用于后续的边界检查。
    """
    return (Path(workspace) / path).expanduser().resolve()


def is_path_within(workspace: str, path: Path) -> bool:
    """判断已解析的绝对路径是否位于工作目录内。

    必须用 is_relative_to 而不是字符串前缀匹配，避免 /workspace-evil 被误判为 /workspace 的子路径。
    """
    return path.is_relative_to(Path(workspace).resolve())
