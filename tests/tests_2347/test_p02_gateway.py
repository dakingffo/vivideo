"""P02 API 网关包单元测试：全量 V1.4 接口路由、参数/状态码契约、收藏分页、缓存设置与流媒体 Range。"""
import sys
import time
from pathlib import Path
from uuid import uuid4

from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'python'))

from vivideo.p02_gateway import app
from vivideo.p09_data_access import database, media_root


def test_v14_gateway_routes_and_contracts(tmp_path, monkeypatch):
    monkeypatch.setenv('VIVIDEO_DATA_DIR', str(tmp_path))
    monkeypatch.setenv('VIVIDEO_MODE', 'demo')
    client = TestClient(app)

    # 静态入口与 no-cache
    root_res = client.get('/')
    assert root_res.status_code == 200
    assert 'no-cache' in root_res.headers.get('cache-control', '')

    # 模型配置与空间选择
    cfg = client.post(
        '/api/model-configs',
        json={'name': 'DS', 'base_url': 'https://api.deepseek.com', 'model': 'deepseek-flash', 'api_key': 'sk-1'},
    )
    assert cfg.status_code == 201
    cid = cfg.json()['id']
    assert 'api_key' not in cfg.json()
    sel = client.put('/api/spaces/learning/model-selection', json={'config_id': cid})
    assert sel.status_code == 200 and sel.json()['selected_id'] == cid

    # 4000 码点校验
    assert client.post('/api/chat', json={'space_id': 'learning', 'message': 'x' * 4001}).status_code == 422
    assert client.post('/api/chat', json={'space_id': 'learning', 'message': '   '}).status_code == 422

    # 会话、请求状态、取消与幂等删除
    s = client.post('/api/spaces/learning/sessions', json={'title': 'V1.4 测试'}).json()
    sid, rid = s['id'], str(uuid4())
    now_ms = int(time.time() * 1000)
    with database('learning') as db:
        db.execute(
            "INSERT INTO requests VALUES (?, ?, 'hello', 1, 'pending', NULL, ?)",
            (rid, sid, time.time()),
        )
        db.execute('INSERT INTO request_attempts VALUES (?, 1, 0)', (rid,))
    st = client.get(f'/api/spaces/learning/sessions/{sid}/requests/{rid}')
    assert st.status_code == 200 and st.json()['status'] == 'pending' and st.json()['retryable'] is False
    can = client.post(f'/api/spaces/learning/sessions/{sid}/requests/{rid}/cancel')
    assert can.status_code == 200 and can.json() == {'request_id': rid, 'status': 'cancelled'}
    # 重复取消 200
    assert client.post(f'/api/spaces/learning/sessions/{sid}/requests/{rid}/cancel').status_code == 200

    # 偏好列表、提议筛选与 PATCH
    pid = str(uuid4())
    rid2 = str(uuid4())
    with database('learning') as db:
        db.execute("INSERT INTO requests VALUES (?, ?, '以后都要简单点', 1, 'complete', '{}', ?)", (rid2, sid, time.time()))
        db.execute("INSERT INTO trait_proposals VALUES (?, ?, ?, '偏好通俗讲解', '以后都要简单点', 'pending', NULL, 1)", (pid, sid, rid2))
    props = client.get(f'/api/spaces/learning/trait-proposals?session_id={sid}&status=pending')
    assert props.status_code == 200 and len(props.json()['proposals']) == 1
    confirmed = client.patch(f'/api/spaces/learning/trait-proposals/{pid}', json={'action': 'confirm'})
    assert confirmed.status_code == 200 and confirmed.json()['proposal']['status'] == 'confirmed'

    # 收藏与缓存接口（含 Range 流读取）
    vid1, vid2 = 'v_col_1', 'v_col_2'
    asset_dir = media_root('learning') / 'assets' / f'{vid1}-owner'
    asset_dir.mkdir(parents=True, exist_ok=True)
    mp4 = asset_dir / 'video.mp4'
    mp4.write_bytes(b'0123456789abcdef')
    with database('learning') as db:
        db.execute("INSERT INTO videos VALUES (?, 'https://vimeo.com/1', 'q', ?)", (vid1, now_ms))
        db.execute("INSERT INTO videos VALUES (?, 'https://vimeo.com/2', 'q', ?)", (vid2, now_ms))
        db.execute(
            "INSERT INTO media_assets(video_id, title, state, relative_path, duration, bytes) VALUES (?, 'V1', 'ready', ?, 60, 16)",
            (vid1, f'assets/{vid1}-owner/video.mp4'),
        )
        db.execute("INSERT INTO media_assets(video_id, title, state, bytes) VALUES (?, 'V2', 'failed', 0)", (vid2,))
        db.execute(
            "INSERT INTO download_jobs(id, kind, target, status, attempts, created, updated) VALUES (?, 'download', ?, 'failed', 1, ?, ?)",
            ('11111111-1111-1111-1111-111111111111', vid2, time.time(), time.time()),
        )

    assert client.put(f'/api/spaces/learning/collections/{vid1}', json={'collected': True}).json()['collected'] is True
    assert client.put(f'/api/spaces/learning/collections/{vid2}', json={'collected': True}).json()['collected'] is True
    p1 = client.get('/api/spaces/learning/collections?limit=1').json()
    assert len(p1['items']) == 1 and p1['next_cursor']
    p2 = client.get(f"/api/spaces/learning/collections?limit=1&cursor={p1['next_cursor']}").json()
    assert len(p2['items']) == 1 and p2['next_cursor'] is None

    # 缓存配额低于已使用返回 409
    assert client.put('/api/spaces/learning/cache/settings', json={'quota_bytes': 8}).status_code == 409
    assert client.put('/api/spaces/learning/cache/settings', json={'quota_bytes': 1024}).status_code == 200

    # 流媒体 Range 与非法 Range 416
    stream_ok = client.get(f'/api/spaces/learning/videos/{vid1}/stream', headers={'Range': 'bytes=0-3'})
    assert stream_ok.status_code == 206 and stream_ok.content == b'0123'
    assert client.get(f'/api/spaces/learning/videos/{vid1}/stream', headers={'Range': 'bytes=bad'}).status_code == 416

    # 播放中、pin 后均不可清理缓存 (409)，播放租约结束且取消 pin 后清理成功
    assert client.put(f'/api/spaces/learning/videos/{vid1}/pin', json={'pinned': True}).status_code == 200
    assert client.delete(f'/api/spaces/learning/videos/{vid1}/cache').status_code == 409
    assert client.put(f'/api/spaces/learning/videos/{vid1}/pin', json={'pinned': False}).status_code == 200
    assert client.delete(f'/api/spaces/learning/videos/{vid1}/cache').status_code == 409
    with database('learning') as db:
        db.execute('UPDATE media_assets SET playback_until=0 WHERE video_id=?', (vid1,))
    assert client.delete(f'/api/spaces/learning/videos/{vid1}/cache').status_code == 200

    # 下载任务列表、重试与取消
    jobs = client.get('/api/spaces/learning/download-jobs?limit=10').json()['items']
    assert len(jobs) == 1
    assert client.post(f"/api/spaces/learning/download-jobs/{jobs[0]['id']}/retry").json()['status'] == 'queued'
    assert client.post(f"/api/spaces/learning/download-jobs/{jobs[0]['id']}/cancel").json()['status'] == 'cancelled'

    # 幂等删除会话
    assert client.delete(f'/api/spaces/learning/sessions/{sid}').json() == {'deleted': True}
    assert client.delete(f'/api/spaces/learning/sessions/{sid}').json() == {'deleted': True}
    assert client.get(f'/api/spaces/learning/sessions/{sid}').status_code == 404
