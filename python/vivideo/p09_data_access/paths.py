"""可写运行目录、空间目录与路径安全校验。"""
import os
from pathlib import Path

from platformdirs import user_data_path

from .errors import StateError

SPACES = ('learning', 'roaming')


def checkout_root() -> Path | None:
    """若以源码目录可编辑方式运行，返回仓库根目录。"""
    root = Path(__file__).resolve().parents[3]
    if (root / 'pyproject.toml').is_file() and (root / 'python' / 'vivideo').resolve() == Path(__file__).resolve().parents[1]:
        return root
    return None


def data_root() -> Path:
    """返回持久化数据根目录，独立于包安装路径。"""
    configured = os.getenv('VIVIDEO_DATA_DIR')
    if configured:
        return Path(configured).expanduser().resolve()
    source = checkout_root()
    return (source / 'data' if source else user_data_path('vivideo', appauthor=False)).resolve()


def bundled_tool(name: str) -> str | None:
    """返回仓库内置的媒体工具可执行文件路径。"""
    source = checkout_root()
    path = source / '.tools' / 'media' / 'bin' / name if source else None
    return str(path) if path and path.is_file() else None


def space_root(space: str) -> Path:
    """校验空间标识并返回该空间的本地数据目录。"""
    if space not in SPACES:
        raise StateError('空间不存在', 404)
    return data_root() / 'spaces' / space


def media_root(space: str) -> Path:
    """返回空间本地媒体根目录。"""
    return space_root(space) / 'media'


def ensure_space_path(space: str, relative: str | None) -> Path:
    """校验相对路径必须落在当前空间媒体目录内且对应文件存在。"""
    if not relative:
        raise StateError('本地文件尚未准备好', 409)
    base = media_root(space).resolve()
    path = (base / relative).resolve()
    if not path.is_relative_to(base) or not path.is_file():
        raise StateError('本地文件不存在', 404)
    return path
