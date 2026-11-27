"""P06 反馈管理服务：幂等反馈状态、不可变事件流水与严格四分之一阈值有效观看。"""
import os
import time
from typing import Any
from uuid import uuid4

from ..p09_data_access import StateError, database, repositories as repo, require_session


class FeedbackService:
    """封装 V1.4 3.3.6 与 4.3.5 节的明确视频反馈与有效观看记录规则。"""

    @staticmethod
    def list_feedback(space: str, sid: str | None = None) -> list[dict[str, Any]]:
        with database(space) as db:
            return repo.list_feedback_rows(db, sid)

    @staticmethod
    def set_feedback(space: str, video_id: str, kind: str | None, sid: str | None = None) -> dict[str, Any]:
        if kind not in ('like', 'dislike', None):
            raise StateError('反馈类型无效', 422)
        with database(space) as db:
            db.execute('BEGIN IMMEDIATE')
            if not db.execute('SELECT 1 FROM videos WHERE id=?', (video_id,)).fetchone():
                raise StateError('视频不在当前空间中', 404)
            if sid is not None:
                require_session(db, sid)
            old = db.execute('SELECT kind FROM video_feedback WHERE video_id=?', (video_id,)).fetchone()
            if (old['kind'] if old else None) != kind:
                now_ms = int(time.time() * 1000)
                if kind is None:
                    db.execute('DELETE FROM video_feedback WHERE video_id=?', (video_id,))
                else:
                    db.execute(
                        '''INSERT INTO video_feedback(video_id, kind, source_session_id, updated)
                           VALUES (?, ?, ?, ?)
                           ON CONFLICT(video_id) DO UPDATE SET
                               kind=excluded.kind,
                               source_session_id=excluded.source_session_id,
                               updated=excluded.updated''',
                        (video_id, kind, sid, now_ms),
                    )
                db.execute(
                    'INSERT INTO feedback_events(id, video_id, kind, session_id, created) VALUES (?, ?, ?, ?, ?)',
                    (str(uuid4()), video_id, kind or 'clear', sid, now_ms),
                )
            return {'video_id': video_id, 'kind': kind}

    @staticmethod
    def record_watch(
        space: str,
        event_id: str,
        video_id: str,
        session_id: str | None,
        watched_seconds: float,
        duration_seconds: float,
    ) -> dict[str, Any]:
        local_enabled = os.getenv('VIVIDEO_LOCAL_VIDEO', '1') != '0'
        with database(space) as db:
            db.execute('BEGIN IMMEDIATE')
            if not db.execute('SELECT 1 FROM videos WHERE id=?', (video_id,)).fetchone():
                raise StateError('视频不在当前空间中', 404)
            if session_id is not None:
                require_session(db, session_id)
            if local_enabled:
                asset = db.execute('SELECT duration FROM media_assets WHERE video_id=?', (video_id,)).fetchone()
                if asset and asset['duration'] > 0:
                    if abs(duration_seconds - asset['duration']) > max(1.0, asset['duration'] * 0.01):
                        raise StateError('观看记录时长与本地视频不一致', 422)
                    duration_seconds = float(asset['duration'])
            old = db.execute('SELECT * FROM watch_events WHERE id=?', (event_id,)).fetchone()
            if old is not None and (
                old['video_id'] != video_id
                or old['session_id'] != session_id
                or abs(old['duration_seconds'] - duration_seconds) > 1.0
            ):
                raise StateError('观看记录 ID 已用于不同内容', 409)
            # 严格超过总时长 1/4 才落库，恰好 25% 不创建记录
            if watched_seconds <= duration_seconds / 4.0:
                return {'recorded': False}
            now_ms = int(time.time() * 1000)
            if old is not None:
                db.execute(
                    'UPDATE watch_events SET watched_seconds=max(watched_seconds, ?), updated=? WHERE id=?',
                    (watched_seconds, now_ms, event_id),
                )
            else:
                db.execute(
                    '''INSERT INTO watch_events(id, video_id, session_id, watched_seconds, duration_seconds, created, updated)
                       VALUES (?, ?, ?, ?, ?, ?, ?)''',
                    (event_id, video_id, session_id, watched_seconds, duration_seconds, now_ms, now_ms),
                )
            return {'recorded': True, 'event_id': event_id}

    @staticmethod
    def list_watch_events(space: str, limit: int = 100) -> list[dict[str, Any]]:
        with database(space) as db:
            return repo.list_watch_events(db, limit=limit)

    @staticmethod
    def build_feedback_summary(db, sid: str | None, personalized: bool) -> dict[str, Any]:
        """按 personalized 作用域返回最小反馈摘要及被拉黑（dislike）视频 ID。"""
        rows = repo.list_feedback_rows(db, None if personalized else sid)
        blocked = sorted({item['video_id'] for item in rows if item['kind'] == 'dislike'})
        return {'feedback': rows[:20], 'blocked_video_ids': blocked}
