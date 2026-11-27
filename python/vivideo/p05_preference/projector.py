"""Markdown 可读记忆投影：数据库事务提交后原子更新，失败不回滚已提交事实且可重建。"""
import os
from pathlib import Path
from uuid import uuid4

from ..p09_data_access import database, space_root


def atomic_markdown(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    temporary = path.with_name('.' + str(uuid4()) + '.tmp')
    try:
        fd = os.open(temporary, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        with os.fdopen(fd, 'w', encoding='utf-8') as stream:
            stream.write(text)
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def export_memories(space: str, sid: str | None = None) -> None:
    """在写锁保护下导出空间记忆与可选会话记忆投影文件。"""
    with database(space) as db:
        db.execute('BEGIN IMMEDIATE')
        traits = [row['text'] for row in db.execute('SELECT text FROM space_traits ORDER BY created, rowid').fetchall()]
        atomic_markdown(
            space_root(space) / 'memory.md',
            '# 空间记忆\n\n' + ('\n'.join('- ' + t for t in traits) or '尚无已确认特征。') + '\n',
        )
        if sid:
            row = db.execute('SELECT * FROM sessions WHERE id=? AND deleted=0', (sid,)).fetchone()
            if row is not None:
                atomic_markdown(
                    space_root(space) / 'sessions' / sid / 'memory.md',
                    row['memory'] or '# 会话记忆\n\n尚无对话。\n',
                )
