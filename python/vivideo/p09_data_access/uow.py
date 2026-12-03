"""P09 工作单元：显式短事务、请求台账代次校验、跨仓储原子提交与会话墓碑删除。"""
import json
import os
import time
from typing import Any, Callable
from uuid import uuid4

from . import repositories as repo
from .connection import database, require_session
from .errors import StateError
from .paths import ensure_space_path, space_root


def request_lease_seconds() -> float:
    return max(300.0, float(os.environ.get('VIVIDEO_TURN_TIMEOUT', '150')) + 30.0)


def _visible_videos_from_db(db, space: str, items: list[dict[str, Any]], local_enabled: bool) -> list[dict[str, Any]]:
    if not local_enabled:
        return items
    visible: list[dict[str, Any]] = []
    for item in items:
        row = db.execute(
            "SELECT a.*, v.url FROM media_assets a JOIN videos v ON v.id=a.video_id WHERE a.video_id=? AND a.state='ready'",
            (item.get('id'),),
        ).fetchone()
        if not row:
            continue
        try:
            ensure_space_path(space, row['relative_path'])
        except StateError:
            continue
        merged = {
            'id': row['video_id'],
            'url': row['url'],
            'title': row['title'] or row['url'],
            'author': row['author'] or '作者未知',
            'summary': row['summary'] or '',
            'duration_seconds': row['duration'] or 0,
            'reason': item.get('reason', '本地缓存视频'),
            'local': True,
            'category': '视频',
            'level': '',
            'style': '',
            'mark': 'VIDEO',
            'subtitle': '',
            'color': 'mint' if space == 'learning' else 'blue',
            **item,
            'cache_state': 'ready',
        }
        visible.append(merged)
    return visible


def _build_snapshot(db, session_row, space: str, local_enabled: bool) -> dict[str, Any]:
    history: list[dict[str, Any]] = []
    turns: list[dict[str, Any]] = []
    evidence_ids = repo.list_evidence_requests(db, session_row['id'])
    for msg in repo.list_messages(db, session_row['id']):
        history.append({'role': msg['role'], 'content': msg['content']})
        if msg['role'] == 'assistant':
            payload = json.loads(msg['payload'])
            rid = payload.get('request_id')
            turns.append({
                'messageIndex': len(history) - 1,
                'videos': _visible_videos_from_db(db, space, payload.get('videos', []), local_enabled),
                'demo': False,
                'requestId': rid,
                'hasEvidence': rid in evidence_ids,
            })
    proposals = [
        dict(row)
        for row in db.execute('SELECT * FROM trait_proposals WHERE session_id=? ORDER BY rowid', (session_row['id'],)).fetchall()
    ]
    return {
        'id': session_row['id'],
        'title': session_row['title'],
        'updated': session_row['updated'],
        'history': history,
        'recommendationTurns': turns,
        'videos': turns[-1]['videos'] if turns else [],
        'demo': False,
        'memory': session_row['memory'],
        'memory_version': session_row['memory_version'],
        'trait_proposals': proposals,
        'current_need': repo.get_need(db, session_row['id']),
    }


class UnitOfWork:
    """封装 V1.4 规定的短事务、组合提交、快照读取及跨表一致性校验。"""

    @staticmethod
    def create_session(space: str, title: str = '新对话') -> dict[str, Any]:
        sid = str(uuid4())
        now_ms = int(time.time() * 1000)
        with database(space) as db:
            db.execute('BEGIN IMMEDIATE')
            repo.insert_session(db, sid, title, now_ms)
        return UnitOfWork.read_snapshot(space, sid)

    @staticmethod
    def read_snapshot(space: str, sid: str, *, local_enabled: bool | None = None) -> dict[str, Any]:
        if local_enabled is None:
            local_enabled = os.getenv('VIVIDEO_LOCAL_VIDEO', '1') != '0'
        with database(space) as db:
            db.execute('BEGIN')
            row = require_session(db, sid)
            return _build_snapshot(db, row, space, local_enabled)

    @staticmethod
    def list_snapshots(space: str, *, local_enabled: bool | None = None) -> list[dict[str, Any]]:
        if local_enabled is None:
            local_enabled = os.getenv('VIVIDEO_LOCAL_VIDEO', '1') != '0'
        with database(space) as db:
            db.execute('BEGIN')
            return [_build_snapshot(db, row, space, local_enabled) for row in repo.list_active_sessions(db)]

    @staticmethod
    def claim_request(
        space: str,
        sid: str,
        rid: str,
        message: str,
        personalized: bool,
        *,
        expected_need_version: int | None = None,
    ) -> tuple[dict[str, Any] | None, int | None]:
        lease = request_lease_seconds()
        local_enabled = os.getenv('VIVIDEO_LOCAL_VIDEO', '1') != '0'
        now = time.time()
        with database(space) as db:
            db.execute('BEGIN IMMEDIATE')
            require_session(db, sid)
            if repo.is_request_cancelled(db, rid):
                raise StateError('请求已取消', 409)
            old = repo.get_request(db, rid)
            if old is not None:
                if old['session_id'] != sid or old['message'] != message or old['personalized'] != int(personalized):
                    raise StateError('请求 ID 已用于不同内容', 409)
                if old['status'] == 'complete':
                    result = json.loads(old['result'])
                    if local_enabled:
                        result['videos'] = _visible_videos_from_db(db, space, result.get('videos', []), True)
                    return result, None
                if old['status'] == 'pending' and now - old['started'] < lease:
                    raise StateError('请求正在处理，请稍后重试', 409)
                if old['status'] == 'cancelled':
                    raise StateError('请求已取消', 409)
                db.execute("UPDATE requests SET status='pending', started=? WHERE id=?", (now, rid))
            else:
                db.execute(
                    'INSERT INTO requests(id, session_id, message, personalized, status, result, started) VALUES (?, ?, ?, ?, ?, ?, ?)',
                    (rid, sid, message, int(personalized), 'pending', None, now),
                )
            current_need = repo.get_need(db, sid)
            if expected_need_version is not None and expected_need_version != current_need['version']:
                raise StateError('当前条件已更新，请核对本轮条件后重试', 409)
            other = db.execute(
                "SELECT id FROM requests WHERE session_id=? AND status='pending' AND id!=? AND started>?",
                (sid, rid, now - lease),
            ).fetchone()
            if other is not None:
                raise StateError('当前会话还有请求正在处理', 409)
            # 使该会话中已过期的其他 pending 请求失效并作废其 draft 计划
            db.execute(
                "UPDATE requests SET status='failed' WHERE session_id=? AND id!=? AND status='pending'",
                (sid, rid),
            )
            db.execute(
                "UPDATE preparations SET status='obsolete' WHERE session_id=? AND status='draft' AND request_id!=?",
                (sid, rid),
            )
            db.execute(
                '''INSERT INTO request_attempts(request_id, generation, need_version)
                   VALUES (?, 1, ?)
                   ON CONFLICT(request_id) DO UPDATE SET
                       generation = generation + 1,
                       need_version = excluded.need_version''',
                (rid, current_need['version']),
            )
            generation = db.execute('SELECT generation FROM request_attempts WHERE request_id=?', (rid,)).fetchone()[0]
            # 同一请求接管后，旧代次遗留 draft 计划置 obsolete
            db.execute(
                "UPDATE preparations SET status='obsolete' WHERE request_id=? AND status='draft' AND generation<?",
                (rid, generation),
            )
            repo.cancel_unreferenced_download_jobs(db)
            return None, int(generation)

    @staticmethod
    def fail_request(space: str, rid: str, generation: int | None = None) -> None:
        with database(space) as db:
            db.execute('BEGIN IMMEDIATE')
            if generation is not None:
                attempt = repo.get_request_attempt(db, rid)
                if not attempt or attempt['generation'] != generation:
                    return
            db.execute("UPDATE requests SET status='failed' WHERE id=? AND status='pending'", (rid,))
            db.execute(
                "UPDATE preparations SET status='obsolete' WHERE request_id=? AND status='draft'",
                (rid,),
            )
            repo.cancel_unreferenced_download_jobs(db)

    @staticmethod
    def cancel_request(space: str, sid: str, rid: str) -> dict[str, str]:
        with database(space) as db:
            db.execute('BEGIN IMMEDIATE')
            require_session(db, sid)
            req = repo.get_session_request(db, sid, rid)
            if req is None:
                raise StateError('请求不在当前会话中', 404)
            if req['status'] == 'complete':
                raise StateError('请求已完成，无法取消', 409)
            if req['status'] == 'cancelled':
                return {'request_id': rid, 'status': 'cancelled'}
            db.execute('INSERT OR IGNORE INTO cancelled_requests(id) VALUES (?)', (rid,))
            db.execute("UPDATE requests SET status='cancelled' WHERE id=? AND status IN ('pending', 'failed')", (rid,))
            db.execute("UPDATE preparations SET status='obsolete' WHERE request_id=? AND status='draft'", (rid,))
            repo.cancel_unreferenced_download_jobs(db)
            return {'request_id': rid, 'status': 'cancelled'}

    @staticmethod
    def assert_request_active(space: str, rid: str, generation: int | None = None) -> None:
        with database(space) as db:
            row = repo.get_request(db, rid)
            if row is None or row['status'] != 'pending':
                raise StateError('请求已取消', 409)
            if generation is not None:
                attempt = repo.get_request_attempt(db, rid)
                if not attempt or attempt['generation'] != generation:
                    raise StateError('请求已由新处理者接管', 409)

    @staticmethod
    def read_request_status(space: str, sid: str, rid: str) -> dict[str, Any]:
        lease = request_lease_seconds()
        local_enabled = os.getenv('VIVIDEO_LOCAL_VIDEO', '1') != '0'
        with database(space) as db:
            db.execute('BEGIN')
            require_session(db, sid)
            row = repo.get_session_request(db, sid, rid)
            if row is None:
                raise StateError('请求不在当前会话中', 404)
            status = row['status']
            retryable = status == 'failed' or (status == 'pending' and time.time() - row['started'] >= lease)
            result = json.loads(row['result']) if row['result'] and status == 'complete' else None
            if result is not None and local_enabled:
                result['videos'] = _visible_videos_from_db(db, space, result.get('videos', []), True)
            return {
                'request_id': rid,
                'session_id': sid,
                'status': status,
                'retryable': bool(retryable),
                'generation': row['generation'],
                'need_version': row['attempt_need_version'],
                'message': row['message'],
                'personalized': bool(row['personalized']),
                'result': result,
            }

    @staticmethod
    def complete_request(
        space: str,
        sid: str,
        rid: str,
        *,
        message: str,
        generation: int | None,
        memory: str,
        protocol: list[dict[str, Any]] | None,
        config_id: str | None,
        model_user: str | None,
        prompt_scope: str | None,
        commit_fn: Callable[[Any, Any, dict[str, Any], int], dict[str, Any]],
    ) -> dict[str, Any]:
        """在单个 BEGIN IMMEDIATE 事务内复核代次与版本后原子提交消息、条件、提议、依据与结果。"""
        with database(space) as db:
            db.execute('BEGIN IMMEDIATE')
            session = require_session(db, sid)
            request = repo.get_request(db, rid)
            if request is not None and request['session_id'] != sid:
                raise StateError('请求不在当前会话中', 404)
            if request is None or request['status'] != 'pending':
                raise StateError('请求已取消或完成', 409)
            if request['message'] != message:
                raise StateError('请求原文不一致', 409)
            attempt = repo.get_request_attempt(db, rid)
            effective_gen = generation if generation is not None else (attempt['generation'] if attempt else 1)
            if generation is not None:
                if not attempt or attempt['generation'] != generation:
                    raise StateError('请求已由新处理者接管', 409)
            current_need = repo.get_need(db, sid)
            if attempt is not None and attempt['need_version'] != current_need['version']:
                raise StateError('当前条件已更新，请重试', 409)

            result = commit_fn(db, session, current_need, effective_gen)
            result = {**result, 'session_id': sid, 'request_id': rid, 'demo': False}

            repo.append_message(db, sid, 'user', message)
            payload: dict[str, Any] = {**result, '_protocol_turn': protocol or [], '_config_id': config_id}
            if model_user and prompt_scope:
                payload['_model_user'] = model_user
                payload['_prompt_scope'] = prompt_scope
            repo.append_message(db, sid, 'assistant', result['message'], payload)
            new_title = message[:40] if session['title'] == '新对话' else session['title']
            db.execute(
                'UPDATE sessions SET title=?, updated=?, memory=?, memory_version=memory_version+1 WHERE id=?',
                (new_title, int(time.time() * 1000), memory, sid),
            )
            db.execute(
                "UPDATE requests SET status='complete', result=? WHERE id=?",
                (json.dumps(result, ensure_ascii=False), rid),
            )
            return result

    @staticmethod
    def confirm_trait(space: str, proposal_id: str, action: str, edited_text: str | None = None) -> dict[str, Any]:
        """按 V1.4 表 3-11 与 3.4.2 节处理偏好提议确认、合并、忽略与幂等回放。"""
        if action not in ('confirm', 'ignore'):
            raise StateError('无效的提议操作', 422)
        with database(space) as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT * FROM trait_proposals WHERE id=?', (proposal_id,)).fetchone()
            if row is None:
                raise StateError('特征提议不存在', 404)
            require_session(db, row['session_id'])
            status = row['status']
            if action == 'ignore':
                if status == 'ignored':
                    return {'proposal': dict(row), 'trait': None}
                if status in ('confirmed', 'merged'):
                    raise StateError('已确认的提议不能忽略', 409)
                db.execute("UPDATE trait_proposals SET status='ignored' WHERE id=?", (proposal_id,))
                updated = db.execute('SELECT * FROM trait_proposals WHERE id=?', (proposal_id,)).fetchone()
                return {'proposal': dict(updated), 'trait': None}

            # action == 'confirm'
            if status == 'ignored':
                raise StateError('已忽略的提议不能再次确认', 409)
            if status in ('confirmed', 'merged'):
                resolved_id = row['resolved_trait_id']
                trait = db.execute('SELECT * FROM space_traits WHERE id=?', (resolved_id,)).fetchone() if resolved_id else None
                if trait is None:
                    raise StateError('对应偏好已被删除，请重新建立偏好', 409)
                return {'proposal': dict(row), 'trait': dict(trait)}

            text = (edited_text if edited_text is not None else row['text']).strip()
            if not text or len(text) > 200:
                raise StateError('偏好文本长度须在 1～200 字之间', 422)
            existing = db.execute('SELECT * FROM space_traits WHERE text=?', (text,)).fetchone()
            if existing is not None:
                trait_id = existing['id']
                next_status = 'merged'
            else:
                trait_id = str(uuid4())
                next_status = 'confirmed'
                db.execute(
                    'INSERT INTO space_traits(id, text, source_kind, source_proposal, created) VALUES (?, ?, ?, ?, ?)',
                    (trait_id, text, 'dialogue', proposal_id, int(time.time() * 1000)),
                )
            db.execute(
                'UPDATE trait_proposals SET status=?, resolved_trait_id=? WHERE id=?',
                (next_status, trait_id, proposal_id),
            )
            updated = db.execute('SELECT * FROM trait_proposals WHERE id=?', (proposal_id,)).fetchone()
            trait = db.execute('SELECT * FROM space_traits WHERE id=?', (trait_id,)).fetchone()
            return {'proposal': dict(updated), 'trait': dict(trait)}

    @staticmethod
    def delete_session(space: str, sid: str) -> dict[str, bool]:
        """严格按 V1.4 表 5-5 执行墓碑标记、置空外部会话引用与按外键顺序删除业务记录，支持幂等。"""
        now_ms = int(time.time() * 1000)
        with database(space) as db:
            db.execute('BEGIN IMMEDIATE')
            row = repo.get_session(db, sid)
            if row is None:
                raise StateError('会话不存在', 404)
            if row['deleted'] == 1:
                return {'deleted': True}
            # 1. 先标记墓碑并清空标题与摘要
            db.execute("UPDATE sessions SET deleted=1, title='', memory=?, updated=? WHERE id=?", ('', now_ms, sid))
            # 2. 保留长期偏好、明确反馈与观看记录，解除与本会话的关联
            db.execute('UPDATE space_traits SET source_proposal=NULL WHERE source_proposal IN (SELECT id FROM trait_proposals WHERE session_id=?)', (sid,))
            db.execute('UPDATE trait_proposals SET resolved_trait_id=NULL WHERE session_id=?', (sid,))
            db.execute('UPDATE video_feedback SET source_session_id=NULL WHERE source_session_id=?', (sid,))
            db.execute('UPDATE feedback_events SET session_id=NULL WHERE session_id=?', (sid,))
            db.execute('UPDATE watch_events SET session_id=NULL WHERE session_id=?', (sid,))
            # 3. 置计划失效并取消无其他引用的自动任务
            db.execute("UPDATE preparations SET status='obsolete' WHERE session_id=?", (sid,))
            repo.cancel_unreferenced_download_jobs(db)
            # 4. 按外键依赖先子后父清理会话关联数据
            db.execute(
                'DELETE FROM pending_recommendations WHERE request_id IN (SELECT id FROM requests WHERE session_id=?) OR plan_id IN (SELECT id FROM preparations WHERE session_id=?)',
                (sid, sid),
            )
            db.execute('DELETE FROM plan_candidates WHERE plan_id IN (SELECT id FROM preparations WHERE session_id=?)', (sid,))
            db.execute(
                'DELETE FROM recommendation_items WHERE request_id IN (SELECT request_id FROM recommendation_evidence WHERE session_id=?)',
                (sid,),
            )
            db.execute('DELETE FROM recommendation_evidence WHERE session_id=?', (sid,))
            db.execute('DELETE FROM need_revisions WHERE session_id=?', (sid,))
            db.execute('DELETE FROM session_needs WHERE session_id=?', (sid,))
            db.execute('DELETE FROM trait_proposals WHERE session_id=?', (sid,))
            db.execute('DELETE FROM preparations WHERE session_id=?', (sid,))
            db.execute('DELETE FROM messages WHERE session_id=?', (sid,))
            db.execute('DELETE FROM cancelled_requests WHERE id IN (SELECT id FROM requests WHERE session_id=?)', (sid,))
            db.execute('DELETE FROM request_attempts WHERE request_id IN (SELECT id FROM requests WHERE session_id=?)', (sid,))
            db.execute('DELETE FROM requests WHERE session_id=?', (sid,))
        path = space_root(space) / 'sessions' / sid / 'memory.md'
        path.unlink(missing_ok=True)
        try:
            path.parent.rmdir()
        except OSError:
            pass
        return {'deleted': True}

    @staticmethod
    def cleanup_expired_draft_plans(space: str) -> int:
        """按 V1.4 3.4.2 节回收失效 draft 计划：先短事务接管超时 pending 请求并递增代次，再核对清理仍为 draft 的失效计划。"""
        lease = request_lease_seconds()
        now = time.time()
        with database(space) as db:
            db.execute('BEGIN IMMEDIATE')
            # 对超时未决的 pending 请求先递增 generation 并终止旧处理权
            stale_pending = db.execute(
                """SELECT r.id
                   FROM requests r
                   JOIN preparations p ON p.request_id = r.id
                   WHERE p.status = 'draft' AND r.status = 'pending' AND r.started <= ?""",
                (now - lease,),
            ).fetchall()
            for row in stale_pending:
                db.execute("UPDATE requests SET status='failed' WHERE id=? AND status='pending'", (row['id'],))
                db.execute(
                    'UPDATE request_attempts SET generation = generation + 1 WHERE request_id=?',
                    (row['id'],),
                )
            # 只回收仍为 draft 且确实失效（会话已删 / 请求非 pending / 代次不匹配）的计划
            cursor = db.execute(
                """UPDATE preparations
                   SET status='obsolete'
                   WHERE status='draft'
                     AND (
                         session_id IN (SELECT id FROM sessions WHERE deleted=1)
                         OR request_id NOT IN (SELECT id FROM requests WHERE status='pending')
                         OR generation != COALESCE(
                             (SELECT a.generation FROM request_attempts a WHERE a.request_id = preparations.request_id),
                             -1
                         )
                     )"""
            )
            cleaned = cursor.rowcount
            if cleaned:
                repo.cancel_unreferenced_download_jobs(db)
            return int(cleaned)
