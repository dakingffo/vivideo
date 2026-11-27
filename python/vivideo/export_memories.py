"""从空间 SQLite 数据库重建 Markdown 记忆投影。"""
import sys

from .p05_preference import export_memories
from .p09_data_access import SPACES


def main() -> None:
    targets = sys.argv[1:] or list(SPACES)
    for space in targets:
        export_memories(space)


if __name__ == '__main__':
    main()
