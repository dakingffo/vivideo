"""P04 推荐处理包单元测试：三态条件合并、硬条件校验、<=20/<=3 上限、证据冻结与晚到按预留 rank 补位（无二次调模型）。"""
import json
import sys
import time
from pathlib import Path
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'python'))

from vivideo.p04_recommendation import RecommendationService, commit_need, matches, merge_need, publish_ready_recommendations
from vivideo.p09_data_access import UnitOfWork, database, media_root


def test_conditions_merge_and_hard_match():
    need = {'version': 0, 'conditions': {}, 'pending_question': ''}
    n1 = merge_need(need, {'topic': {'state': 'specified', 'value': '数据库'}, 'max_duration_seconds': {'state': 'specified', 'value': 1200}})
    assert n1['conditions']['max_duration_seconds']['value'] == 1200
    # 未提及字段保留；unrestricted 解除上限
    n2 = merge_need(n1, {'style': {'state': 'specified', 'value': '实战'}})
    assert n2['conditions']['max_duration_seconds']['value'] == 1200
    n3 = merge_need(n2, {'max_duration_seconds': {'state': 'unrestricted'}})
    assert n3['conditions']['max_duration_seconds']['state'] == 'unrestricted'

    # 未知时长（0 或缺失）不能通过时长上限校验
    assert matches(n1['conditions'], {'title': 'DB', 'duration_seconds': 0}) is False
    assert matches(n1['conditions'], {'title': 'DB', 'duration_seconds': 900}) is True
    cond_excl = {'excluded_terms': {'state': 'specified', 'value': ['广告']}}
    assert matches(cond_excl, {'title': '数据库广告课', 'summary': ''}) is False


def test_late_ready_publishes_by_reserved_rank_without_model(tmp_path, monkeypatch):
    monkeypatch.setenv('VIVIDEO_DATA_DIR', str(tmp_path))
    s = UnitOfWork.create_session('learning', '晚到补位')
    sid, rid = s['id'], str(uuid4())
    _, gen = UnitOfWork.claim_request('learning', sid, rid, '推荐两条', True)

    v1, v2 = 'v_rank1', 'v_rank2'
    now_ms = int(time.time() * 1000)

    # v2 预先就绪，v1 还在 queued；模型排序为 [v1 (rank=1), v2 (rank=2)]
    d2 = media_root('learning') / 'assets' / f'{v2}-o'
    d2.mkdir(parents=True, exist_ok=True)
    (d2 / 'video.mp4').write_bytes(b'v2')

    def commit_fn(db, _sess, _prev, eff_g):
        need = commit_need(db, sid, rid, {'patch': {'topic': {'state': 'specified', 'value': '算法'}}, 'evidence': '推荐两条'}, '推荐两条')
        db.execute("INSERT INTO videos VALUES (?, 'https://vimeo.com/11', '算法', ?)", (v1, now_ms))
        db.execute("INSERT INTO videos VALUES (?, 'https://vimeo.com/22', '算法', ?)", (v2, now_ms))
        db.execute("INSERT INTO media_assets(video_id, title, state, duration) VALUES (?, '第一名', 'queued', 300)", (v1,))
        db.execute("INSERT INTO media_assets(video_id, title, state, relative_path, duration, bytes) VALUES (?, '第二名', 'ready', ?, 300, 2)", (v2, f'assets/{v2}-o/video.mp4'))
        pid = str(uuid4())
        db.execute(
            """INSERT INTO preparations(id, session_id, request_id, revision, phase, topic, queries, status, generation, expected_need_version, need_version, created)
               VALUES (?, ?, ?, 1, 'recommending', '算法', '["算法"]', 'active', ?, 0, ?, ?)""",
            (pid, sid, rid, eff_g, need['version'], time.time()),
        )
        db.execute('INSERT INTO plan_candidates VALUES (?, ?), (?, ?)', (pid, v1, pid, v2))
        db.execute(
            "INSERT INTO pending_recommendations VALUES (?, ?, ?, 1, '理由1', '{}'), (?, ?, ?, 2, '理由2', '{}')",
            (pid, rid, v1, pid, rid, v2),
        )
        RecommendationService.create_evidence(db, sid, rid, need, {'candidates': [{'id': v1, 'url': 'https://vimeo.com/11', 'title': '第一名'}, {'id': v2, 'url': 'https://vimeo.com/22', 'title': '第二名'}]})
        frozen = RecommendationService.freeze_items(db, rid, [{'id': v2, 'url': 'https://vimeo.com/22', 'title': '第二名', 'reason': '理由2'}])
        return {'message': '先给你就绪的一条。', 'videos': frozen, 'trait_proposals': [], 'current_need': need, 'has_evidence': True}

    res = UnitOfWork.complete_request(
        'learning', sid, rid,
        message='推荐两条', generation=gen, memory='m', protocol=[], config_id='c',
        model_user=None, prompt_scope=None, commit_fn=commit_fn,
    )
    assert [v['id'] for v in res['videos']] == [v2]

    # 随后 v1 下载完成，触发短事务补位发布：v1 必须占据 rank=1（排在 v2 前面），且不覆盖 v2 已有事实
    d1 = media_root('learning') / 'assets' / f'{v1}-o'
    d1.mkdir(parents=True, exist_ok=True)
    (d1 / 'video.mp4').write_bytes(b'v1')
    with database('learning') as db:
        db.execute('BEGIN IMMEDIATE')
        db.execute(
            "UPDATE media_assets SET state='ready', relative_path=?, bytes=2 WHERE video_id=?",
            (f'assets/{v1}-o/video.mp4', v1),
        )
        publish_ready_recommendations(db, 'learning', sid)
        rows = db.execute('SELECT video_id, rank FROM recommendation_items WHERE request_id=? ORDER BY rank', (rid,)).fetchall()
        assert [(r['video_id'], r['rank']) for r in rows] == [(v1, 1), (v2, 2)]
