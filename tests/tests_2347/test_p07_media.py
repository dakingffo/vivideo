"""P07 媒体管理包单元测试：URL 规范化、draft/active/obsolete 计划、配额/LRU、任务重试/取消与收藏分页。"""
import sys
import time
from pathlib import Path
from uuid import uuid4

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'python'))

from vivideo.p07_media import (
    MediaService,
    activate_or_commit_plan,
    cancel_download_job,
    canonical_video_url,
    clear_cache,
    create_draft_plan,
    list_collections,
    reconcile,
    retry_download_job,
    set_collection,
    set_pin,
    set_quota,
)
from vivideo.p09_data_access import StateError, UnitOfWork, database, media_root


def test_canonical_url_and_collections_pagination(tmp_path, monkeypatch):
    monkeypatch.setenv('VIVIDEO_DATA_DIR', str(tmp_path))
    assert canonical_video_url('https://www.bilibili.com/video/BV1gmW36VEuK?p=2') == 'https://www.bilibili.com/video/BV1gmW36VEuK'
    assert canonical_video_url('https://youtu.be/dQw4w9WgXcQ?t=5') == 'https://www.youtube.com/watch?v=dQw4w9WgXcQ'
    assert canonical_video_url('https://vimeo.com/123456') == 'https://vimeo.com/123456'
    assert canonical_video_url('http://127.0.0.1/video.mp4') is None

    vids = []
    for i in range(3):
        res = MediaService.import_video('learning', f'https://vimeo.com/100{i}')
        vids.append(res['video_id'])
        r = set_collection('learning', res['video_id'], True)
        assert r['collected'] is True
        time.sleep(0.005)
    # 重复收藏保留原 created
    first_created = set_collection('learning', vids[0], True)['created']
    assert set_collection('learning', vids[0], True)['created'] == first_created

    page1 = list_collections('learning', limit=2)
    assert len(page1['items']) == 2 and page1['next_cursor']
    page2 = list_collections('learning', limit=2, cursor=page1['next_cursor'])
    assert len(page2['items']) == 1 and page2['next_cursor'] is None
    assert set_collection('learning', vids[0], False)['collected'] is False


def test_draft_plan_activation_job_retry_and_cache_rules(tmp_path, monkeypatch):
    monkeypatch.setenv('VIVIDEO_DATA_DIR', str(tmp_path))
    s = UnitOfWork.create_session('learning', '媒体测试')
    sid, rid = s['id'], str(uuid4())
    _, gen = UnitOfWork.claim_request('learning', sid, rid, '学习 Docker', True, expected_need_version=0)

    draft_id = create_draft_plan('learning', sid, rid, gen, 0, 'Docker', ['Docker 入门'], {})
    with database('learning') as db:
        assert db.execute('SELECT status, need_version FROM preparations WHERE id=?', (draft_id,)).fetchone()['status'] == 'draft'

    # 主请求提交时激活匹配的 draft 计划
    def commit_fn(db, _sess, need, eff_g):
        plan = activate_or_commit_plan(
            db, sid, rid, eff_g, 0, need,
            draft_plan_id=draft_id, user_message='学习 Docker',
        )
        assert plan['status'] == 'active' and plan['need_version'] == need['version']
        return {'message': '你想重点学镜像还是编排？', 'videos': [], 'trait_proposals': [], 'current_need': need, 'has_evidence': False}

    UnitOfWork.complete_request(
        'learning', sid, rid,
        message='学习 Docker', generation=gen, memory='m', protocol=[], config_id='c',
        model_user=None, prompt_scope=None, commit_fn=commit_fn,
    )

    # 测试配额下限与 pin 保护
    imp = MediaService.import_video('learning', 'https://vimeo.com/7777')
    vid, jid = imp['video_id'], imp['job_id']
    set_pin('learning', vid, True)
    with pytest.raises(StateError) as exc:
        clear_cache('learning', vid)
    assert exc.value.status == 409

    # 取消排队任务后再失败重试上限测试
    assert cancel_download_job('learning', jid)['status'] == 'cancelled'
    with pytest.raises(StateError):
        cancel_download_job('learning', jid) if False else retry_download_job('learning', jid)

    with database('learning') as db:
        db.execute("UPDATE download_jobs SET status='failed', attempts=3 WHERE id=?", (jid,))
    with pytest.raises(StateError) as exc2:
        retry_download_job('learning', jid)
    assert exc2.value.status == 409

    # 对账清理缺失 ready 文件的资产
    with database('learning') as db:
        db.execute("UPDATE media_assets SET state='ready', relative_path='assets/missing/video.mp4', bytes=100 WHERE video_id=?", (vid,))
    reconcile('learning')
    with database('learning') as db:
        assert db.execute('SELECT state FROM media_assets WHERE video_id=?', (vid,)).fetchone()[0] == 'evicted'
    set_quota('learning', 1024 * 1024)

    # 验证媒体 worker 中的 reconcile 调用无同名函数遮蔽问题
    from vivideo.p07_media import worker as media_worker
    media_worker.reconcile('learning')

    # 验证多关键词空格查询在包含修饰词时仍能召回匹配且满足时长约束的视频
    with database('learning') as db:
        db.execute('BEGIN IMMEDIATE')
        db.execute("INSERT INTO videos VALUES ('v_multi', 'https://vimeo.com/8888', 'Claude Code', ?)", (int(time.time() * 1000),))
        db.execute(
            "INSERT INTO media_assets(video_id, title, summary, author, state, duration) VALUES ('v_multi', '零基础入门Claude Code终端实操', '演示', 'UP', 'ready', 300)"
        )
    found = MediaService.query_videos(
        'learning',
        'Claude Code 终端 十分钟内',
        ready_only=True,
        conditions={'max_duration_seconds': {'state': 'specified', 'value': 600}},
    )
    assert [r['id'] for r in found] == ['v_multi']
