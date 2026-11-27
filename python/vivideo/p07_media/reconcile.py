"""P07 启动与定期对账：回收失效 draft 计划、修复缺失资产标记、清理过期临时目录与孤儿文件。"""
import shutil
import time

from ..p09_data_access import StateError, UnitOfWork, database, media_root
from . import service


def reconcile(space: str) -> None:
    """崩溃恢复与一致性对账，确保 ready 对应真实文件且不误删仍有效的活跃任务。"""
    UnitOfWork.cleanup_expired_draft_plans(space)
    now = time.time()
    staging = media_root(space) / 'staging'
    staging.mkdir(parents=True, exist_ok=True)
    with database(space) as db:
        db.execute('BEGIN IMMEDIATE')
        for row in db.execute('SELECT * FROM videos WHERE id NOT IN (SELECT video_id FROM media_assets)').fetchall():
            service.upsert_video(db, dict(row))
        for row in db.execute("SELECT * FROM media_assets WHERE state='ready'").fetchall():
            try:
                service.asset_path(space, row['relative_path'])
            except StateError:
                db.execute("UPDATE media_assets SET state='evicted', relative_path=NULL, bytes=0 WHERE video_id=?", (row['video_id'],))
        active = {
            r['id']: r['owner']
            for r in db.execute("SELECT id, owner FROM download_jobs WHERE status IN ('running', 'queued')").fetchall()
        }
        for path in staging.iterdir():
            if path.name not in active and now - path.stat().st_mtime > 60:
                shutil.rmtree(path, ignore_errors=True)
            elif path.is_dir():
                for attempt in path.iterdir():
                    if attempt.is_dir() and attempt.name != active.get(path.name) and now - attempt.stat().st_mtime > 60:
                        shutil.rmtree(attempt, ignore_errors=True)
        known = {r[0] for r in db.execute("SELECT relative_path FROM media_assets WHERE state='ready'").fetchall()}
        assets_dir = media_root(space) / 'assets'
        if assets_dir.exists():
            for directory in assets_dir.iterdir():
                if (
                    directory.is_dir()
                    and not any(str(p.relative_to(media_root(space))) in known for p in directory.iterdir())
                    and now - directory.stat().st_mtime > 3600
                ):
                    shutil.rmtree(directory, ignore_errors=True)
