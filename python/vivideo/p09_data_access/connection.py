"""SQLite 连接工厂：空间库独立文件、外键开启、5 秒锁等待与权限控制。"""
import os
import sqlite3
from contextlib import contextmanager

from .errors import StateError
from .paths import data_root, space_root
from .schema import SETTINGS_SCHEMA, SPACE_SCHEMA

LOCK_TIMEOUT_SECONDS = 5.0


def _table_columns(db: sqlite3.Connection, table: str) -> set[str]:
    return {row['name'] for row in db.execute(f'PRAGMA table_info({table})').fetchall()}


def _migrate_legacy_space_db(db: sqlite3.Connection) -> None:
    """兼容升级历史 space.db：补齐 V1.4 新增字段并迁移旧状态值。"""
    st_cols = _table_columns(db, 'space_traits')
    if 'source_kind' not in st_cols:
        db.execute("ALTER TABLE space_traits ADD COLUMN source_kind TEXT NOT NULL DEFAULT 'manual'")
        db.execute("UPDATE space_traits SET source_kind='dialogue' WHERE source_proposal IS NOT NULL")

    tp_cols = _table_columns(db, 'trait_proposals')
    if 'resolved_trait_id' not in tp_cols:
        db.execute('ALTER TABLE trait_proposals ADD COLUMN resolved_trait_id TEXT')
    if 'generation' not in tp_cols:
        db.execute('ALTER TABLE trait_proposals ADD COLUMN generation INTEGER NOT NULL DEFAULT 1')
    db.execute("UPDATE trait_proposals SET status='confirmed' WHERE status='accepted'")
    db.execute("UPDATE trait_proposals SET status='ignored' WHERE status='rejected'")

    prep_cols = _table_columns(db, 'preparations')
    if 'conditions' not in prep_cols:
        db.execute("ALTER TABLE preparations ADD COLUMN conditions TEXT NOT NULL DEFAULT '{}'")
    if 'generation' not in prep_cols:
        db.execute('ALTER TABLE preparations ADD COLUMN generation INTEGER NOT NULL DEFAULT 1')
    if 'expected_need_version' not in prep_cols:
        db.execute('ALTER TABLE preparations ADD COLUMN expected_need_version INTEGER NOT NULL DEFAULT 0')
    if 'need_version' not in prep_cols:
        db.execute('ALTER TABLE preparations ADD COLUMN need_version INTEGER')
    db.execute("UPDATE preparations SET status='obsolete' WHERE status='superseded'")
    db.execute("UPDATE preparations SET status='active' WHERE status IN ('queued', 'searching')")
    db.execute("UPDATE preparations SET status='completed' WHERE status='prepared'")

    pr_cols = _table_columns(db, 'pending_recommendations')
    if 'rank' not in pr_cols:
        db.execute('ALTER TABLE pending_recommendations ADD COLUMN rank INTEGER NOT NULL DEFAULT 1')
    if 'facts' not in pr_cols:
        db.execute("ALTER TABLE pending_recommendations ADD COLUMN facts TEXT NOT NULL DEFAULT '{}'")

    db.execute("UPDATE download_jobs SET status='succeeded' WHERE status='complete'")
    db.execute('CREATE UNIQUE INDEX IF NOT EXISTS idx_requests_id_session ON requests(id, session_id)')
    db.commit()


def _open_sqlite(path, schema_sql: str, *, migrate_space: bool = False) -> sqlite3.Connection:
    fd = os.open(path, os.O_CREAT | os.O_RDWR, 0o600)
    os.close(fd)
    os.chmod(path, 0o600)
    db = sqlite3.connect(path, timeout=LOCK_TIMEOUT_SECONDS)
    db.row_factory = sqlite3.Row
    db.execute('PRAGMA foreign_keys=ON')
    db.executescript(schema_sql)
    if migrate_space:
        _migrate_legacy_space_db(db)
    return db


@contextmanager
def database(space: str):
    """打开当前空间独立的 space.db，并在退出时提交或回滚。"""
    root = space_root(space)
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(root, 0o700)
    db = _open_sqlite(root / 'space.db', SPACE_SCHEMA, migrate_space=True)
    try:
        with db:
            yield db
    except sqlite3.OperationalError as exc:
        if 'locked' in str(exc).lower() or 'busy' in str(exc).lower():
            raise StateError('数据库繁忙，请稍后重试', 503) from exc
        raise
    finally:
        db.close()


@contextmanager
def settings_database():
    """打开全局 settings.db（模型配置与空间选择），目录 0700、文件 0600。"""
    root = data_root()
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(root, 0o700)
    db = _open_sqlite(root / 'settings.db', SETTINGS_SCHEMA)
    try:
        with db:
            yield db
    except sqlite3.OperationalError as exc:
        if 'locked' in str(exc).lower() or 'busy' in str(exc).lower():
            raise StateError('配置库繁忙，请稍后重试', 503) from exc
        raise
    finally:
        db.close()


def require_session(db: sqlite3.Connection, sid: str) -> sqlite3.Row:
    """确认会话存在且未被删除墓碑标记。"""
    row = db.execute('SELECT * FROM sessions WHERE id=? AND deleted=0', (sid,)).fetchone()
    if row is None:
        raise StateError('会话不存在或已删除', 404)
    return row
