"""P09 参数化 SQL 仓储辅助：所有写 helper 共享调用方连接与事务。"""
import json
import sqlite3
import time
from typing import Any


def get_session(db: sqlite3.Connection, sid: str) -> sqlite3.Row | None:
    return db.execute('SELECT * FROM sessions WHERE id=?', (sid,)).fetchone()


def list_active_sessions(db: sqlite3.Connection) -> list[sqlite3.Row]:
    return db.execute('SELECT * FROM sessions WHERE deleted=0 ORDER BY updated DESC').fetchall()


def insert_session(db: sqlite3.Connection, sid: str, title: str, updated_ms: int) -> None:
    db.execute('INSERT INTO sessions(id, title, updated) VALUES (?, ?, ?)', (sid, title, updated_ms))


def list_messages(db: sqlite3.Connection, sid: str) -> list[sqlite3.Row]:
    return db.execute('SELECT * FROM messages WHERE session_id=? ORDER BY id', (sid,)).fetchall()


def list_recent_messages(db: sqlite3.Connection, sid: str, limit: int = 30) -> list[sqlite3.Row]:
    rows = db.execute('SELECT * FROM messages WHERE session_id=? ORDER BY id DESC LIMIT ?', (sid, limit)).fetchall()
    return list(reversed(rows))


def append_message(db: sqlite3.Connection, sid: str, role: str, content: str, payload: dict[str, Any] | None = None) -> None:
    db.execute(
        'INSERT INTO messages(session_id, role, content, payload) VALUES (?, ?, ?, ?)',
        (sid, role, content, json.dumps(payload or {}, ensure_ascii=False)),
    )


def get_need(db: sqlite3.Connection, sid: str) -> dict[str, Any]:
    row = db.execute('SELECT * FROM session_needs WHERE session_id=?', (sid,)).fetchone()
    if not row:
        return {'version': 0, 'conditions': {}, 'pending_question': ''}
    return {
        'version': row['version'],
        'conditions': json.loads(row['conditions']),
        'pending_question': row['pending_question'],
    }


def save_need_revision(
    db: sqlite3.Connection,
    sid: str,
    rid: str,
    version: int,
    conditions: dict[str, Any],
    pending_question: str,
    evidence: str,
    created_ms: int,
) -> None:
    raw = json.dumps(conditions, ensure_ascii=False)
    db.execute(
        '''INSERT INTO session_needs(session_id, version, conditions, pending_question)
           VALUES (?, ?, ?, ?)
           ON CONFLICT(session_id) DO UPDATE SET
               version=excluded.version,
               conditions=excluded.conditions,
               pending_question=excluded.pending_question''',
        (sid, version, raw, pending_question),
    )
    db.execute(
        'INSERT INTO need_revisions(session_id, version, request_id, conditions, pending_question, evidence, created) VALUES (?, ?, ?, ?, ?, ?, ?)',
        (sid, version, rid, raw, pending_question, evidence, created_ms),
    )


def list_need_revisions(db: sqlite3.Connection, sid: str) -> list[dict[str, Any]]:
    rows = db.execute('SELECT * FROM need_revisions WHERE session_id=? ORDER BY version', (sid,)).fetchall()
    return [dict(r) for r in rows]


def update_pending_question(db: sqlite3.Connection, sid: str, rid: str, need: dict[str, Any], question: str) -> None:
    raw = json.dumps(need['conditions'], ensure_ascii=False)
    db.execute(
        '''INSERT INTO session_needs(session_id, version, conditions, pending_question)
           VALUES (?, ?, ?, ?)
           ON CONFLICT(session_id) DO UPDATE SET pending_question=excluded.pending_question''',
        (sid, need['version'], raw, question),
    )
    db.execute(
        'UPDATE need_revisions SET pending_question=? WHERE session_id=? AND version=? AND request_id=?',
        (question, sid, need['version'], rid),
    )


def get_request(db: sqlite3.Connection, rid: str) -> sqlite3.Row | None:
    return db.execute('SELECT * FROM requests WHERE id=?', (rid,)).fetchone()


def get_session_request(db: sqlite3.Connection, sid: str, rid: str) -> sqlite3.Row | None:
    return db.execute(
        '''SELECT r.*, a.generation, a.need_version AS attempt_need_version
           FROM requests r
           LEFT JOIN request_attempts a ON a.request_id = r.id
           WHERE r.id=? AND r.session_id=?''',
        (rid, sid),
    ).fetchone()


def is_request_cancelled(db: sqlite3.Connection, rid: str) -> bool:
    return db.execute('SELECT 1 FROM cancelled_requests WHERE id=?', (rid,)).fetchone() is not None


def get_request_attempt(db: sqlite3.Connection, rid: str) -> sqlite3.Row | None:
    return db.execute('SELECT * FROM request_attempts WHERE request_id=?', (rid,)).fetchone()


def list_traits(db: sqlite3.Connection) -> list[dict[str, Any]]:
    return [dict(r) for r in db.execute('SELECT * FROM space_traits ORDER BY created, rowid').fetchall()]


def list_proposals(
    db: sqlite3.Connection,
    *,
    sid: str | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    clauses: list[str] = ['s.deleted=0']
    args: list[Any] = []
    if sid is not None:
        clauses.append('p.session_id=?')
        args.append(sid)
    if status is not None:
        clauses.append('p.status=?')
        args.append(status)
    sql = f'''SELECT p.* FROM trait_proposals p
              JOIN sessions s ON s.id = p.session_id
              WHERE {' AND '.join(clauses)}
              ORDER BY p.rowid'''
    return [dict(r) for r in db.execute(sql, args).fetchall()]


def list_evidence_requests(db: sqlite3.Connection, sid: str) -> set[str]:
    return {
        row[0]
        for row in db.execute('SELECT request_id FROM recommendation_evidence WHERE session_id=?', (sid,)).fetchall()
    }


def latest_plan(db: sqlite3.Connection, sid: str) -> sqlite3.Row | None:
    return db.execute(
        "SELECT * FROM preparations WHERE session_id=? AND status!='obsolete' ORDER BY revision DESC LIMIT 1",
        (sid,),
    ).fetchone()


def latest_active_plan(db: sqlite3.Connection, sid: str) -> sqlite3.Row | None:
    return db.execute(
        "SELECT * FROM preparations WHERE session_id=? AND status IN ('active', 'completed', 'failed') ORDER BY revision DESC LIMIT 1",
        (sid,),
    ).fetchone()


def cancel_unreferenced_download_jobs(db: sqlite3.Connection) -> None:
    """取消失效计划的搜索/推荐任务，以及不再被任何有效计划或保留资产引用的自动下载任务。"""
    db.execute(
        """UPDATE download_jobs
           SET status='cancelled', reserved=0, owner=NULL
           WHERE kind IN ('search', 'recommend')
             AND status IN ('queued', 'running')
             AND target IN (SELECT id FROM preparations WHERE status='obsolete')"""
    )
    db.execute(
        """UPDATE download_jobs
           SET status='cancelled', reserved=0, owner=NULL
           WHERE kind='download'
             AND status IN ('queued', 'running')
             AND manual=0
             AND target NOT IN (
                 SELECT c.video_id
                 FROM plan_candidates c
                 JOIN preparations p ON p.id = c.plan_id
                 JOIN sessions s ON s.id = p.session_id
                 WHERE p.status != 'obsolete' AND s.deleted = 0
             )
             AND target NOT IN (SELECT video_id FROM media_assets WHERE pinned = 1)"""
    )


def upsert_video_row(db: sqlite3.Connection, video_id: str, url: str, query: str = '', created_ms: int | None = None) -> None:
    db.execute(
        'INSERT OR IGNORE INTO videos(id, url, query, created) VALUES (?, ?, ?, ?)',
        (video_id, url, query, created_ms or int(time.time() * 1000)),
    )


def upsert_media_asset_meta(
    db: sqlite3.Connection,
    video_id: str,
    title: str = '',
    summary: str = '',
    author: str = '',
) -> None:
    title_s = str(title or '')[:500]
    summary_s = str(summary or '')[:4000]
    author_s = str(author or '')[:200]
    db.execute(
        'INSERT OR IGNORE INTO media_assets(video_id, title, summary, author) VALUES (?, ?, ?, ?)',
        (video_id, title_s, summary_s, author_s),
    )
    db.execute(
        """UPDATE media_assets
           SET title = CASE WHEN title='' THEN ? ELSE title END,
               summary = CASE WHEN summary='' THEN ? ELSE summary END,
               author = CASE WHEN author='' THEN ? ELSE author END
           WHERE video_id=?""",
        (title_s, summary_s, author_s, video_id),
    )


def list_feedback_rows(db: sqlite3.Connection, sid: str | None = None) -> list[dict[str, Any]]:
    query = '''SELECT f.*, v.url, COALESCE(a.title, '') AS title
               FROM video_feedback f
               JOIN videos v ON v.id = f.video_id
               LEFT JOIN media_assets a ON a.video_id = v.id'''
    if sid is not None:
        query += ' WHERE f.source_session_id=?'
        args: tuple[Any, ...] = (sid,)
    else:
        args = ()
    query += ' ORDER BY f.updated DESC'
    return [dict(r) for r in db.execute(query, args).fetchall()]


def list_watch_events(db: sqlite3.Connection, limit: int = 100) -> list[dict[str, Any]]:
    return [
        dict(r)
        for r in db.execute(
            'SELECT w.*, v.url FROM watch_events w JOIN videos v ON w.video_id=v.id ORDER BY w.updated DESC LIMIT ?',
            (limit,),
        ).fetchall()
    ]


def get_evidence_record(db: sqlite3.Connection, sid: str, rid: str) -> dict[str, Any] | None:
    row = db.execute(
        'SELECT * FROM recommendation_evidence WHERE request_id=? AND session_id=?',
        (rid, sid),
    ).fetchone()
    if not row:
        return None
    result = dict(row)
    for key in ('conditions', 'context', 'observations'):
        result[key] = json.loads(result[key])
    result['items'] = [
        {'rank': item['rank'], 'created': item['created'], 'facts': json.loads(item['facts'])}
        for item in db.execute('SELECT * FROM recommendation_items WHERE request_id=? ORDER BY rank', (rid,)).fetchall()
    ]
    return result
