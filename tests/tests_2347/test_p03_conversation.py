"""P03 会话编排包单元测试：协议整轮裁剪、CallContext/PendingChangeSet、MCP draft->active 原子提交与失败丢弃。"""
import asyncio
import json
import sys
import time
from pathlib import Path
from uuid import uuid4

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'python'))

from vivideo.p03_conversation import CallContext, ConversationService, PendingChangeSet, model_history
from vivideo.p08_model_adapter import ModelConfigInput, ModelGateway, create_config, select_config
from vivideo.p09_data_access import UnitOfWork, database, media_root, repositories as repo


def test_model_history_whole_turn_trimming_and_config_isolation(tmp_path, monkeypatch):
    monkeypatch.setenv('VIVIDEO_DATA_DIR', str(tmp_path))
    s = UnitOfWork.create_session('learning', '裁剪测试')
    sid = s['id']
    with database('learning') as db:
        db.execute('BEGIN IMMEDIATE')
        for idx in range(4):
            cfg = 'cfg_old' if idx == 0 else 'cfg_new'
            repo.append_message(db, sid, 'user', f'u{idx}')
            repo.append_message(
                db, sid, 'assistant', f'a{idx}',
                {
                    '_config_id': cfg,
                    '_protocol_turn': [
                        {'role': 'assistant', 'content': None, 'tool_calls': [{'id': f'c{idx}', 'function': {'name': 't', 'arguments': '{}'}}]},
                        {'role': 'tool', 'tool_call_id': f'c{idx}', 'content': 'ok' * 80},
                    ],
                },
            )

    # 不同 config_id 不回放；预算裁剪按整轮保留工具配对
    hist = model_history('learning', sid, 'cfg_new', max_chars=500)
    assert all(m.get('content') != 'u0' for m in hist)
    tool_calls = [tc['id'] for m in hist if m.get('tool_calls') for tc in m['tool_calls']]
    tool_results = [m['tool_call_id'] for m in hist if m.get('role') == 'tool']
    assert tool_calls == tool_results and len(tool_calls) >= 1


def test_process_turn_with_mcp_draft_activation_and_failure_cleanup(tmp_path, monkeypatch):
    monkeypatch.setenv('VIVIDEO_DATA_DIR', str(tmp_path))
    monkeypatch.setenv('VIVIDEO_LOCAL_VIDEO', '1')
    cfg = create_config(ModelConfigInput(name='Fake', base_url='https://api.example.com', model='deepseek-flash', api_key='sk'))
    select_config('learning', cfg['id'])
    s = UnitOfWork.create_session('learning', 'MCP 编排')
    sid = s['id']

    # 预先放入一条本地就绪视频
    vid = 'video_ready_py'
    asset_dir = media_root('learning') / 'assets' / f'{vid}-owner'
    asset_dir.mkdir(parents=True, exist_ok=True)
    (asset_dir / 'video.mp4').write_bytes(b'mp4')
    with database('learning') as db:
        db.execute('BEGIN IMMEDIATE')
        db.execute("INSERT INTO videos VALUES (?, 'https://vimeo.com/999', 'python', ?)", (vid, int(time.time() * 1000)))
        db.execute(
            "INSERT INTO media_assets(video_id, title, summary, author, state, relative_path, duration, bytes) VALUES (?, 'Python 实战', '入门代码', 'UP', 'ready', ?, 600, 3)",
            (vid, f'assets/{vid}-owner/video.mp4'),
        )

    step = {'n': 0}

    async def fake_complete(self, messages, tools, *, timeout, max_tokens=2400):
        step['n'] += 1
        if step['n'] == 1:
            return {
                'role': 'assistant',
                'content': '',
                'tool_calls': [
                    {
                        'id': 'tc_need',
                        'type': 'function',
                        'function': {
                            'name': 'update_current_need',
                            'arguments': json.dumps({
                                'patch': {'topic': {'state': 'specified', 'value': 'Python'}, 'max_duration_seconds': {'state': 'specified', 'value': 1200}},
                                'evidence': '想看 20 分钟以内的 Python 视频，以后都推荐实战',
                            }),
                        },
                    },
                    {
                        'id': 'tc_query',
                        'type': 'function',
                        'function': {'name': 'query_local_videos', 'arguments': json.dumps({'query': 'Python'})},
                    },
                    {
                        'id': 'tc_trait',
                        'type': 'function',
                        'function': {
                            'name': 'propose_space_traits',
                            'arguments': json.dumps({'traits': [{'text': '偏好实战向教程', 'evidence': '以后都推荐实战'}]}),
                        },
                    },
                ],
            }
        return {
            'role': 'assistant',
            'content': '',
            'tool_calls': [
                {
                    'id': 'tc_resp',
                    'type': 'function',
                    'function': {
                        'name': 'respond_to_user',
                        'arguments': json.dumps({
                            'text': '为你找到这条 10 分钟的 Python 实战视频。',
                            'recommendations': [{'video_id': vid, 'reason': '时长 10 分钟符合 20 分钟上限'}],
                        }),
                    },
                }
            ],
        }

    monkeypatch.setattr(ModelGateway, 'complete', fake_complete)
    rid = str(uuid4())
    result = asyncio.run(
        ConversationService.process_turn(
            'learning', sid, rid, '想看 20 分钟以内的 Python 视频，以后都推荐实战',
            personalized=True, expected_need_version=0,
        )
    )
    assert result['videos'][0]['id'] == vid
    assert result['current_need']['version'] == 1
    assert len(result['trait_proposals']) == 1
    assert result['has_evidence'] is True

    # 测试：模型途中失败时，MCP 中创建的 draft 计划在 fail_request 时转为 obsolete
    step['n'] = 0

    async def failing_complete(self, messages, tools, *, timeout, max_tokens=2400):
        step['n'] += 1
        if step['n'] == 1:
            return {
                'role': 'assistant',
                'content': '',
                'tool_calls': [
                    {
                        'id': 'tc_prep',
                        'type': 'function',
                        'function': {
                            'name': 'prepare_domain_videos',
                            'arguments': json.dumps({'topic': 'Rust', 'queries': ['Rust 教程'], 'new_topic': True}),
                        },
                    }
                ],
            }
        raise RuntimeError('model crash')

    monkeypatch.setattr(ModelGateway, 'complete', failing_complete)
    rid2 = str(uuid4())
    with pytest.raises(RuntimeError):
        asyncio.run(ConversationService.process_turn('learning', sid, rid2, '换看 Rust', True, expected_need_version=1))

    with database('learning') as db:
        draft_statuses = [r[0] for r in db.execute('SELECT status FROM preparations WHERE request_id=?', (rid2,)).fetchall()]
        assert draft_statuses == ['obsolete']
        assert repo.get_need(db, sid)['version'] == 1  # 未被污染

    ctx = CallContext(space_id='learning', session_id=sid)
    assert ctx.generation == 1 and isinstance(PendingChangeSet().catalog, dict)
