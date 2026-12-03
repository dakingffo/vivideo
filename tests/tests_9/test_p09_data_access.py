"""P09 数据访问包单元测试：V1.4 Schema、组合外键、权限、请求台账、draft 回收与表 5-5 墓碑删除。"""
import os
import sqlite3
import stat
import sys
import time
from pathlib import Path
from uuid import uuid4

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'python'))

from vivideo.p09_data_access import StateError, UnitOfWork, database, settings_database, space_root


def test_schema_permissions_and_composite_foreign_keys(tmp_path, monkeypatch):
    monkeypatch.setenv('VIVIDEO_DATA_DIR', str(tmp_path))
    with settings_database() as db:
        tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        assert {'model_configs', 'model_selections'} <= tables

    with database('learning') as db:
        tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        expected = {
            'sessions', 'messages', 'requests', 'request_attempts', 'cancelled_requests',
            'session_needs', 'need_revisions', 'trait_proposals', 'space_traits',
            'videos', 'media_assets', 'preparations', 'plan_candidates',
            'pending_recommendations', 'download_jobs', 'media_settings',
            'video_feedback', 'feedback_events', 'watch_events',
            'recommendation_evidence', 'recommendation_items', 'collections',
        }
        assert expected <= tables
        assert db.execute('PRAGMA foreign_keys').fetchone()[0] == 1

        # 组合外键阻止跨会话绑定 need_revisions / recommendation_evidence
        s1, s2, r1 = str(uuid4()), str(uuid4()), str(uuid4())
        now_ms = int(time.time() * 1000)
        db.execute('INSERT INTO sessions(id, title, updated) VALUES (?, ?, ?)', (s1, 'S1', now_ms))
        db.execute('INSERT INTO sessions(id, title, updated) VALUES (?, ?, ?)', (s2, 'S2', now_ms))
        db.execute(
            "INSERT INTO requests(id, session_id, message, personalized, status, started) VALUES (?, ?, 'hi', 1, 'pending', ?)",
            (r1, s1, time.time()),
        )
        with pytest.raises(sqlite3.IntegrityError):
            db.execute(
                "INSERT INTO need_revisions VALUES (?, 1, ?, '{}', '', 'hi', ?)",
                (s2, r1, now_ms),
            )

    mode_dir = stat.S_IMODE((space_root('learning')).stat().st_mode)
    mode_db = stat.S_IMODE((space_root('learning') / 'space.db').stat().st_mode)
    assert mode_dir == 0o700
    assert mode_db == 0o600
    with pytest.raises(StateError) as exc:
        space_root('unknown')
    assert exc.value.status == 404


def test_request_claim_cancel_retryable_and_generation(tmp_path, monkeypatch):
    monkeypatch.setenv('VIVIDEO_DATA_DIR', str(tmp_path))
    s = UnitOfWork.create_session('learning', '测试会话')
    sid, rid = s['id'], str(uuid4())

    cached, gen1 = UnitOfWork.claim_request('learning', sid, rid, '找 Python 视频', True, expected_need_version=0)
    assert cached is None
    assert gen1 == 1

    status = UnitOfWork.read_request_status('learning', sid, rid)
    assert status['status'] == 'pending'
    assert status['retryable'] is False
    assert status['generation'] == 1

    # 同键超时后变为 retryable=True（status 仍为 pending）
    with database('learning') as db:
        db.execute('UPDATE requests SET started=? WHERE id=?', (time.time() - 400, rid))
    stale = UnitOfWork.read_request_status('learning', sid, rid)
    assert stale['status'] == 'pending'
    assert stale['retryable'] is True

    # 同键接管递增 generation，旧代次 fail_request 不生效
    _, gen2 = UnitOfWork.claim_request('learning', sid, rid, '找 Python 视频', True, expected_need_version=0)
    assert gen2 == 2
    UnitOfWork.fail_request('learning', rid, generation=gen1)
    assert UnitOfWork.read_request_status('learning', sid, rid)['status'] == 'pending'

    cancelled = UnitOfWork.cancel_request('learning', sid, rid)
    assert cancelled == {'request_id': rid, 'status': 'cancelled'}
    # 重复取消幂等
    assert UnitOfWork.cancel_request('learning', sid, rid) == {'request_id': rid, 'status': 'cancelled'}

    # 已 complete 的请求不可取消（409）
    rid2 = str(uuid4())
    _, g = UnitOfWork.claim_request('learning', sid, rid2, '第二个请求', True, expected_need_version=0)
    UnitOfWork.complete_request(
        'learning', sid, rid2,
        message='第二个请求', generation=g, memory='m', protocol=[], config_id='cfg',
        model_user=None, prompt_scope=None,
        commit_fn=lambda db, sess, need, eff_g: {'message': '好的', 'videos': [], 'trait_proposals': [], 'current_need': need, 'has_evidence': False},
    )
    with pytest.raises(StateError) as exc:
        UnitOfWork.cancel_request('learning', sid, rid2)
    assert exc.value.status == 409


def test_delete_session_table_5_5_and_draft_cleanup(tmp_path, monkeypatch):
    monkeypatch.setenv('VIVIDEO_DATA_DIR', str(tmp_path))
    s = UnitOfWork.create_session('roaming', '待删会话')
    sid, rid = s['id'], str(uuid4())
    _, gen = UnitOfWork.claim_request('roaming', sid, rid, '风景视频', True, expected_need_version=0)

    vid = 'video_test_1'
    pid = str(uuid4())
    plan_id = str(uuid4())
    now_ms = int(time.time() * 1000)
    with database('roaming') as db:
        db.execute("INSERT INTO videos VALUES (?, 'https://vimeo.com/123', '风景', ?)", (vid, now_ms))
        db.execute("INSERT INTO media_assets(video_id, state) VALUES (?, 'missing')", (vid,))
        db.execute(
            "INSERT INTO trait_proposals VALUES (?, ?, ?, '喜欢治愈系', '风景视频', 'confirmed', NULL, ?)",
            (pid, sid, rid, gen),
        )
        tid = str(uuid4())
        db.execute(
            "INSERT INTO space_traits VALUES (?, '喜欢治愈系', 'dialogue', ?, ?)",
            (tid, pid, now_ms),
        )
        db.execute('UPDATE trait_proposals SET resolved_trait_id=? WHERE id=?', (tid, pid))
        db.execute("INSERT INTO video_feedback VALUES (?, 'like', ?, ?)", (vid, sid, now_ms))
        db.execute("INSERT INTO feedback_events VALUES (?, ?, 'like', ?, ?)", (str(uuid4()), vid, sid, now_ms))
        db.execute("INSERT INTO watch_events VALUES (?, ?, ?, 30, 60, ?, ?)", (str(uuid4()), vid, sid, now_ms, now_ms))
        db.execute(
            """INSERT INTO preparations(id, session_id, request_id, revision, phase, topic, queries, status, generation, expected_need_version, created)
               VALUES (?, ?, ?, 1, 'clarifying', '风景', '["风景"]', 'draft', ?, 0, ?)""",
            (plan_id, sid, rid, gen, time.time()),
        )

    # 先测超时 draft 回收
    with database('roaming') as db:
        db.execute('UPDATE requests SET started=? WHERE id=?', (time.time() - 500, rid))
    assert UnitOfWork.cleanup_expired_draft_plans('roaming') == 1
    with database('roaming') as db:
        assert db.execute('SELECT status FROM preparations WHERE id=?', (plan_id,)).fetchone()[0] == 'obsolete'

    # 再测表 5-5 墓碑删除
    assert UnitOfWork.delete_session('roaming', sid) == {'deleted': True}
    # 重复删除幂等
    assert UnitOfWork.delete_session('roaming', sid) == {'deleted': True}

    with pytest.raises(StateError) as exc:
        UnitOfWork.read_snapshot('roaming', sid)
    assert exc.value.status == 404

    with database('roaming') as db:
        row = db.execute('SELECT deleted, title, memory FROM sessions WHERE id=?', (sid,)).fetchone()
        assert row['deleted'] == 1 and row['title'] == '' and row['memory'] == ''
        assert db.execute('SELECT COUNT(*) FROM requests WHERE session_id=?', (sid,)).fetchone()[0] == 0
        assert db.execute('SELECT COUNT(*) FROM trait_proposals WHERE session_id=?', (sid,)).fetchone()[0] == 0
        trait = db.execute('SELECT source_kind, source_proposal FROM space_traits WHERE id=?', (tid,)).fetchone()
        assert trait['source_kind'] == 'dialogue' and trait['source_proposal'] is None
        assert db.execute('SELECT source_session_id FROM video_feedback WHERE video_id=?', (vid,)).fetchone()[0] is None
        assert db.execute('SELECT session_id FROM feedback_events WHERE video_id=?', (vid,)).fetchone()[0] is None
        assert db.execute('SELECT session_id FROM watch_events WHERE video_id=?', (vid,)).fetchone()[0] is None


def test_delete_session_legacy_request_attempts_without_cascade(tmp_path, monkeypatch):
    monkeypatch.setenv('VIVIDEO_DATA_DIR', str(tmp_path))
    s = UnitOfWork.create_session('learning', '旧库兼容')
    sid, rid = s['id'], str(uuid4())
    _, gen = UnitOfWork.claim_request('learning', sid, rid, '测试', True)
    UnitOfWork.fail_request('learning', rid, gen)
    # 模拟历史 space.db 中 request_attempts 无 ON DELETE CASCADE 的建表约束
    with database('learning') as db:
        db.execute('PRAGMA foreign_keys=OFF')
        db.execute('DROP TABLE request_attempts')
        db.execute('CREATE TABLE request_attempts (request_id TEXT PRIMARY KEY REFERENCES requests(id), generation INTEGER NOT NULL, need_version INTEGER NOT NULL)')
        db.execute('INSERT INTO request_attempts VALUES (?, 1, 0)', (rid,))
        db.execute('PRAGMA foreign_keys=ON')
    assert UnitOfWork.delete_session('learning', sid) == {'deleted': True}
