"""P06 反馈管理包单元测试：幂等反馈状态、clear 事件、严格 >25% 有效观看与作用域摘要。"""
import sys
import time
from pathlib import Path
from uuid import uuid4

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'python'))

from vivideo.p06_feedback import FeedbackService
from vivideo.p09_data_access import StateError, UnitOfWork, database


def _seed_video(space: str, vid: str, duration: float = 100.0):
    with database(space) as db:
        db.execute('BEGIN IMMEDIATE')
        db.execute("INSERT INTO videos VALUES (?, ?, 'q', ?)", (vid, f'https://vimeo.com/{vid}', int(time.time() * 1000)))
        db.execute("INSERT INTO media_assets(video_id, title, state, duration) VALUES (?, 'T', 'ready', ?)", (vid, duration))


def test_feedback_idempotency_events_and_scope(tmp_path, monkeypatch):
    monkeypatch.setenv('VIVIDEO_DATA_DIR', str(tmp_path))
    s1 = UnitOfWork.create_session('learning', 'S1')['id']
    s2 = UnitOfWork.create_session('learning', 'S2')['id']
    _seed_video('learning', 'v1')
    _seed_video('learning', 'v2')

    assert FeedbackService.set_feedback('learning', 'v1', 'like', s1) == {'video_id': 'v1', 'kind': 'like'}
    # 重复同状态不产生重复事件
    FeedbackService.set_feedback('learning', 'v1', 'like', s1)
    FeedbackService.set_feedback('learning', 'v1', None, s1)
    FeedbackService.set_feedback('learning', 'v2', 'dislike', s2)

    with database('learning') as db:
        events = [r['kind'] for r in db.execute('SELECT kind FROM feedback_events ORDER BY rowid').fetchall()]
        assert events == ['like', 'clear', 'dislike']
        assert db.execute("SELECT COUNT(*) FROM feedback_events WHERE video_id='v2'").fetchone()[0] == 1

        # personalized=False 只读取当前会话来源的反馈
        scoped = FeedbackService.build_feedback_summary(db, s1, personalized=False)
        assert scoped['blocked_video_ids'] == []
        full = FeedbackService.build_feedback_summary(db, s1, personalized=True)
        assert full['blocked_video_ids'] == ['v2']


def test_watch_threshold_dedup_and_validation(tmp_path, monkeypatch):
    monkeypatch.setenv('VIVIDEO_DATA_DIR', str(tmp_path))
    s1 = UnitOfWork.create_session('learning', 'S1')['id']
    _seed_video('learning', 'v1', duration=100.0)
    eid = str(uuid4())

    # 恰好 25% 不入库
    assert FeedbackService.record_watch('learning', eid, 'v1', s1, 25.0, 100.0) == {'recorded': False}
    assert FeedbackService.list_watch_events('learning') == []

    # 严格超过 25% 入库，并按 max 更新
    assert FeedbackService.record_watch('learning', eid, 'v1', s1, 25.1, 100.0)['recorded'] is True
    assert FeedbackService.record_watch('learning', eid, 'v1', s1, 60.0, 100.0)['recorded'] is True
    events = FeedbackService.list_watch_events('learning')
    assert len(events) == 1 and events[0]['watched_seconds'] == 60.0

    # 同 UUID 用于不同视频报错
    _seed_video('learning', 'v2', duration=100.0)
    with pytest.raises(StateError):
        FeedbackService.record_watch('learning', eid, 'v2', s1, 50.0, 100.0)

    # 本地权威时长不一致返回 422
    with pytest.raises(StateError) as exc:
        FeedbackService.record_watch('learning', str(uuid4()), 'v1', s1, 50.0, 200.0)
    assert exc.value.status == 422
