"""P05 偏好管理包单元测试：手动增改删、expected_text 乐观锁、提议确认/忽略/合并及 Markdown 投影。"""
import sys
import time
from pathlib import Path
from uuid import uuid4

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'python'))

from vivideo.p05_preference import PreferenceService, export_memories
from vivideo.p09_data_access import StateError, UnitOfWork, database, space_root


def test_manual_trait_crud_and_optimistic_lock(tmp_path, monkeypatch):
    monkeypatch.setenv('VIVIDEO_DATA_DIR', str(tmp_path))
    traits = PreferenceService.add_trait('learning', '偏重代码实战')
    assert len(traits) == 1
    assert traits[0]['source_kind'] == 'manual'
    tid = traits[0]['id']

    # 乐观锁冲突返回 409
    with pytest.raises(StateError) as exc:
        PreferenceService.edit_trait('learning', tid, '偏重原理', expected_text='错误旧值')
    assert exc.value.status == 409

    updated = PreferenceService.edit_trait('learning', tid, '偏重系统设计', expected_text='偏重代码实战')
    assert updated[0]['text'] == '偏重系统设计'
    assert '偏重系统设计' in (space_root('learning') / 'memory.md').read_text(encoding='utf-8')

    PreferenceService.delete_trait('learning', tid)
    assert PreferenceService.list_traits('learning') == []


def test_proposal_confirm_merge_ignore_and_replay(tmp_path, monkeypatch):
    monkeypatch.setenv('VIVIDEO_DATA_DIR', str(tmp_path))
    session = UnitOfWork.create_session('learning', '偏好测试')
    sid, rid = session['id'], str(uuid4())
    _, gen = UnitOfWork.claim_request('learning', sid, rid, '以后都推荐 15 分钟以内的实战视频', True)

    with database('learning') as db:
        db.execute('BEGIN IMMEDIATE')
        # evidence 不在用户原话中的提议会被过滤
        rows = PreferenceService.stage_proposals(
            db, sid, rid, gen, '以后都推荐 15 分钟以内的实战视频',
            [
                {'text': '偏好短时长实战', 'evidence': '以后都推荐 15 分钟以内的实战视频'},
                {'text': '喜欢长纪录片', 'evidence': '伪造的证据'},
            ],
        )
        assert len(rows) == 1
        pid = rows[0]['id']

    # 确认提议 -> confirmed
    res = PreferenceService.confirm_trait('learning', pid, 'confirm', '偏好15分钟内实战')
    assert res['proposal']['status'] == 'confirmed'
    assert res['trait']['source_kind'] == 'dialogue'
    assert res['trait']['text'] == '偏好15分钟内实战'
    trait_id = res['trait']['id']

    # 重复确认回放同一偏好
    replay = PreferenceService.confirm_trait('learning', pid, 'confirm')
    assert replay['trait']['id'] == trait_id

    # 已确认再忽略 -> 409
    with pytest.raises(StateError) as exc:
        PreferenceService.confirm_trait('learning', pid, 'ignore')
    assert exc.value.status == 409

    # 相同文本新提议 -> merged
    UnitOfWork.fail_request('learning', rid, gen)
    rid2 = str(uuid4())
    _, gen2 = UnitOfWork.claim_request('learning', sid, rid2, '依然偏好15分钟内实战', True)
    with database('learning') as db:
        db.execute('BEGIN IMMEDIATE')
        rows2 = PreferenceService.stage_proposals(
            db, sid, rid2, gen2, '依然偏好15分钟内实战',
            [{'text': '偏好15分钟内实战', 'evidence': '依然偏好15分钟内实战'}],
        )
        pid2 = rows2[0]['id']
    merged = PreferenceService.confirm_trait('learning', pid2, 'confirm')
    assert merged['proposal']['status'] == 'merged'
    assert merged['trait']['id'] == trait_id

    # 对应偏好被删除后再确认回放 -> 409
    PreferenceService.delete_trait('learning', trait_id)
    with pytest.raises(StateError) as exc2:
        PreferenceService.confirm_trait('learning', pid, 'confirm')
    assert exc2.value.status == 409

    # 忽略流程及不可再确认
    UnitOfWork.fail_request('learning', rid2, gen2)
    rid3 = str(uuid4())
    _, gen3 = UnitOfWork.claim_request('learning', sid, rid3, '不要太长', True)
    with database('learning') as db:
        db.execute('BEGIN IMMEDIATE')
        pid3 = PreferenceService.stage_proposals(
            db, sid, rid3, gen3, '不要太长',
            [{'text': '拒绝超长视频', 'evidence': '不要太长'}],
        )[0]['id']
    ignored = PreferenceService.confirm_trait('learning', pid3, 'ignore')
    assert ignored['proposal']['status'] == 'ignored'
    assert PreferenceService.confirm_trait('learning', pid3, 'ignore')['proposal']['status'] == 'ignored'
    with pytest.raises(StateError) as exc3:
        PreferenceService.confirm_trait('learning', pid3, 'confirm')
    assert exc3.value.status == 409

    export_memories('learning', sid)
    assert (space_root('learning') / 'sessions' / sid / 'memory.md').is_file()
