"""长期偏好增改删、乐观锁编辑与提议确认/合并服务。"""
import time
from typing import Any
from uuid import uuid4

from ..p09_data_access import StateError, UnitOfWork, database, repositories as repo, require_session
from .projector import export_memories


def _safe_export(space: str, sid: str | None = None) -> None:
    # V1.4 表 3-4：投影失败不撤销已提交数据库事实，可通过 export_memories 重建。
    try:
        export_memories(space, sid)
    except OSError:
        pass


class PreferenceService:
    """P05 偏好管理核心服务。"""

    @staticmethod
    def list_traits(space: str) -> list[dict[str, Any]]:
        with database(space) as db:
            return repo.list_traits(db)

    @staticmethod
    def add_trait(space: str, text: str) -> list[dict[str, Any]]:
        clean = text.strip()
        if not clean or len(clean) > 200:
            raise StateError('偏好文本长度须在 1～200 字之间', 422)
        with database(space) as db:
            db.execute('BEGIN IMMEDIATE')
            db.execute(
                'INSERT OR IGNORE INTO space_traits(id, text, source_kind, source_proposal, created) VALUES (?, ?, ?, ?, ?)',
                (str(uuid4()), clean, 'manual', None, int(time.time() * 1000)),
            )
        _safe_export(space)
        return PreferenceService.list_traits(space)

    @staticmethod
    def edit_trait(space: str, trait_id: str, text: str, expected_text: str) -> list[dict[str, Any]]:
        clean = text.strip()
        if not clean or len(clean) > 200:
            raise StateError('偏好文本长度须在 1～200 字之间', 422)
        with database(space) as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT text FROM space_traits WHERE id=?', (trait_id,)).fetchone()
            if row is None:
                raise StateError('特征不存在', 404)
            if row['text'] != expected_text:
                raise StateError('偏好已被修改，请刷新后重试', 409)
            if db.execute('SELECT 1 FROM space_traits WHERE text=? AND id!=?', (clean, trait_id)).fetchone():
                raise StateError('偏好已存在', 409)
            db.execute('UPDATE space_traits SET text=? WHERE id=?', (clean, trait_id))
        _safe_export(space)
        return PreferenceService.list_traits(space)

    @staticmethod
    def delete_trait(space: str, trait_id: str) -> None:
        with database(space) as db:
            db.execute('BEGIN IMMEDIATE')
            if not db.execute('DELETE FROM space_traits WHERE id=?', (trait_id,)).rowcount:
                raise StateError('特征不存在', 404)
        _safe_export(space)

    @staticmethod
    def list_proposals(
        space: str,
        *,
        session_id: str | None = None,
        status: str | None = None,
    ) -> list[dict[str, Any]]:
        if status is not None and status not in ('pending', 'confirmed', 'ignored', 'merged'):
            raise StateError('无效的提议状态筛选', 422)
        with database(space) as db:
            db.execute('BEGIN')
            if session_id is not None:
                require_session(db, session_id)
            return repo.list_proposals(db, sid=session_id, status=status)

    @staticmethod
    def confirm_trait(
        space: str,
        proposal_id: str,
        action: str,
        edited_text: str | None = None,
    ) -> dict[str, Any]:
        result = UnitOfWork.confirm_trait(space, proposal_id, action, edited_text)
        if action == 'confirm':
            _safe_export(space)
        return {**result, 'traits': PreferenceService.list_traits(space)}

    @staticmethod
    def stage_proposals(
        db,
        sid: str,
        rid: str,
        generation: int,
        user_message: str,
        proposals: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        """在主请求提交事务内校验原话证据并写入待确认长期特征提议。"""
        rows: list[dict[str, Any]] = []
        for proposal in proposals[:8]:
            text = str(proposal.get('text') or '').strip()
            evidence = str(proposal.get('evidence') or '').strip()
            if not text or len(text) > 200 or not evidence or evidence not in user_message:
                continue
            pid = str(uuid4())
            db.execute(
                '''INSERT INTO trait_proposals(id, session_id, request_id, text, evidence, status, resolved_trait_id, generation)
                   VALUES (?, ?, ?, ?, ?, 'pending', NULL, ?)''',
                (pid, sid, rid, text, evidence, generation),
            )
            rows.append({
                'id': pid,
                'session_id': sid,
                'request_id': rid,
                'text': text,
                'evidence': evidence,
                'status': 'pending',
                'resolved_trait_id': None,
                'generation': generation,
            })
        return rows
