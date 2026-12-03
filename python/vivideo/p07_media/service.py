"""P07 媒体管理服务：视频入库、draft/active/obsolete 预取计划、缓存配额 LRU、任务控制与收藏管理。"""
import base64
import json
import os
import shutil
import time
from typing import Any
from uuid import uuid4

from ..p09_data_access import (
    StateError,
    database,
    ensure_space_path,
    media_root,
    repositories as repo,
    require_session,
)
from .sources import canonical_video_url, video_id_for_url


def enabled() -> bool:
    return os.getenv('VIVIDEO_LOCAL_VIDEO', '1') != '0'


def limits() -> dict[str, int]:
    return {
        'quota': int(os.getenv('VIVIDEO_MEDIA_QUOTA_BYTES', str(20 * 1024**3))),
        'max_file': int(os.getenv('VIVIDEO_VIDEO_MAX_BYTES', str(300 * 1024**2))),
        'max_duration': int(os.getenv('VIVIDEO_VIDEO_MAX_SECONDS', '1800')),
        'batch': max(1, min(5, int(os.getenv('VIVIDEO_PREFETCH_COUNT', '3')))),
    }


def asset_path(space: str, relative: str | None):
    return ensure_space_path(space, relative)


def upsert_video(db, row: dict[str, Any]) -> str:
    url = canonical_video_url(row.get('url'))
    if not url:
        raise StateError('仅支持 Bilibili、YouTube 和 Vimeo 视频直链', 422)
    existing = db.execute('SELECT id FROM videos WHERE url=?', (url,)).fetchone()
    vid = existing['id'] if existing else video_id_for_url(url)
    repo.upsert_video_row(db, vid, url, str(row.get('query') or ''))
    repo.upsert_media_asset_meta(
        db,
        vid,
        title=str(row.get('title') or ''),
        summary=str(row.get('summary') or ''),
        author=str(row.get('author') or ''),
    )
    return vid


def enqueue(db, kind: str, target: str, priority: int = 0, manual: bool = False) -> str:
    old = db.execute(
        "SELECT id FROM download_jobs WHERE kind=? AND target=? AND status IN ('queued', 'running')",
        (kind, target),
    ).fetchone()
    if old:
        db.execute(
            'UPDATE download_jobs SET priority=max(priority, ?), manual=max(manual, ?) WHERE id=?',
            (priority, int(manual), old['id']),
        )
        return old['id']
    jid = str(uuid4())
    now = time.time()
    db.execute(
        'INSERT INTO download_jobs(id, kind, target, priority, manual, created, updated) VALUES (?, ?, ?, ?, ?, ?, ?)',
        (jid, kind, target, priority, int(manual), now, now),
    )
    if kind == 'download':
        db.execute("UPDATE media_assets SET state='queued' WHERE video_id=? AND state!='ready'", (target,))
    return jid


def import_video(space: str, url: str, pinned: bool = False) -> dict[str, Any]:
    with database(space) as db:
        db.execute('BEGIN IMMEDIATE')
        vid = upsert_video(db, {'url': url})
        db.execute('UPDATE media_assets SET pinned=max(pinned, ?) WHERE video_id=?', (int(pinned), vid))
        asset = db.execute('SELECT state, relative_path FROM media_assets WHERE video_id=?', (vid,)).fetchone()
        if asset['state'] == 'ready':
            try:
                asset_path(space, asset['relative_path'])
            except StateError:
                db.execute("UPDATE media_assets SET state='evicted', bytes=0 WHERE video_id=?", (vid,))
        current = db.execute('SELECT state FROM media_assets WHERE video_id=?', (vid,)).fetchone()
        jid = None if current['state'] == 'ready' else enqueue(db, 'download', vid, 100, manual=True)
        return {'video_id': vid, 'job_id': jid, 'state': current['state']}


def set_pin(space: str, video_id: str, pinned: bool) -> dict[str, Any]:
    with database(space) as db:
        db.execute('BEGIN IMMEDIATE')
        if not db.execute('UPDATE media_assets SET pinned=? WHERE video_id=?', (int(pinned), video_id)).rowcount:
            raise StateError('本地视频不存在', 404)
    return {'video_id': video_id, 'pinned': bool(pinned)}


def remove_asset(db, space: str, row) -> None:
    if row['playback_until'] > time.time():
        raise StateError('视频正在播放，请稍后清理', 409)
    paths = [row[k] for k in ('relative_path', 'thumbnail_path', 'subtitle_path') if row[k]]
    directory = None
    if row['relative_path']:
        candidate = (media_root(space) / row['relative_path']).resolve().parent
        if candidate.parent == (media_root(space) / 'assets').resolve():
            directory = candidate
    for rel in paths:
        try:
            asset_path(space, rel).unlink()
        except StateError:
            pass
    if directory:
        shutil.rmtree(directory, ignore_errors=True)
    db.execute(
        "UPDATE media_assets SET state='evicted', relative_path=NULL, thumbnail_path=NULL, subtitle_path=NULL, bytes=0 WHERE video_id=?",
        (row['video_id'],),
    )


def clear_cache(space: str, video_id: str) -> dict[str, str]:
    with database(space) as db:
        db.execute('BEGIN IMMEDIATE')
        row = db.execute('SELECT * FROM media_assets WHERE video_id=?', (video_id,)).fetchone()
        if not row:
            raise StateError('本地视频不存在', 404)
        if row['state'] == 'evicted':
            return {'video_id': video_id, 'state': 'evicted'}
        if row['pinned']:
            raise StateError('请先取消保留，再清理视频', 409)
        if db.execute(
            "SELECT 1 FROM download_jobs WHERE kind='download' AND target=? AND status='running'",
            (video_id,),
        ).fetchone():
            raise StateError('视频正在下载，请先取消任务', 409)
        db.execute(
            "UPDATE download_jobs SET status='cancelled', reserved=0, owner=NULL WHERE kind='download' AND target=? AND status='queued'",
            (video_id,),
        )
        remove_asset(db, space, row)
        return {'video_id': video_id, 'state': 'evicted'}


def latest_plan(db, sid: str):
    return repo.latest_plan(db, sid)


def public_plan(db, plan) -> dict[str, Any]:
    rows = db.execute(
        """SELECT a.video_id, a.title, a.state, a.duration
           FROM plan_candidates c
           JOIN media_assets a ON a.video_id = c.video_id
           WHERE c.plan_id=? AND a.state!='evicted'""",
        (plan['id'],),
    ).fetchall()
    return {k: plan[k] for k in ('id', 'phase', 'topic', 'revision', 'status', 'error', 'need_version')} | {
        'candidates': [dict(r) for r in rows]
    }


def plan_context(space: str, sid: str) -> dict[str, Any]:
    with database(space) as db:
        plan = repo.latest_active_plan(db, sid)
        if not plan:
            return {'phase': 'new', 'topic': '', 'revision': 0}
        return public_plan(db, plan)


def create_draft_plan(
    space: str,
    sid: str,
    rid: str,
    generation: int,
    expected_need_version: int,
    topic: str,
    queries: list[str],
    conditions: dict[str, Any],
    *,
    new_topic: bool = False,
) -> str:
    """在 MCP 阶段以独立短事务创建 draft 计划，绑定请求、代次与版本。"""
    clean_queries = [str(q).strip()[:300] for q in queries[:4] if str(q).strip()] or [topic.strip()[:300]]
    with database(space) as db:
        db.execute('BEGIN IMMEDIATE')
        require_session(db, sid)
        req = db.execute('SELECT status FROM requests WHERE id=? AND session_id=?', (rid, sid)).fetchone()
        if not req or req['status'] != 'pending':
            raise StateError('请求已取消或完成', 409)
        attempt = repo.get_request_attempt(db, rid)
        if not attempt or attempt['generation'] != generation:
            raise StateError('请求已由新处理者接管', 409)
        # 废弃同一请求旧代次遗留的 draft
        db.execute(
            "UPDATE preparations SET status='obsolete' WHERE request_id=? AND status='draft'",
            (rid,),
        )
        prior_active = repo.latest_active_plan(db, sid)
        max_rev_row = db.execute('SELECT COALESCE(MAX(revision), 0) FROM preparations WHERE session_id=?', (sid,)).fetchone()
        revision = int(max_rev_row[0]) + 1
        phase = 'clarifying' if (prior_active is None or new_topic) else 'recommending'
        pid = str(uuid4())
        db.execute(
            '''INSERT INTO preparations(
                   id, session_id, request_id, revision, phase, topic, queries,
                   status, error, conditions, generation, expected_need_version, need_version, created
               ) VALUES (?, ?, ?, ?, ?, ?, ?, 'draft', '', ?, ?, ?, NULL, ?)''',
            (
                pid,
                sid,
                rid,
                revision,
                phase,
                topic.strip()[:200],
                json.dumps(clean_queries, ensure_ascii=False),
                json.dumps(conditions, ensure_ascii=False),
                generation,
                expected_need_version,
                time.time(),
            ),
        )
        return pid


def activate_or_commit_plan(
    db,
    sid: str,
    rid: str,
    generation: int,
    expected_need_version: int,
    need: dict[str, Any],
    *,
    draft_plan_id: str | None = None,
    draft_info: dict[str, Any] | None = None,
    user_message: str = '',
    selected_items: list[dict[str, Any]] = (),
    prior_active=None,
):
    """在主请求提交事务内激活匹配的 draft 计划（或创建新 active 计划），并写入预留 rank 的 pending_recommendations。"""
    plan = None
    if draft_plan_id:
        draft_row = db.execute("SELECT * FROM preparations WHERE id=? AND status='draft'", (draft_plan_id,)).fetchone()
        if (
            draft_row is not None
            and draft_row['session_id'] == sid
            and draft_row['request_id'] == rid
            and draft_row['generation'] == generation
            and draft_row['expected_need_version'] == expected_need_version
        ):
            db.execute("UPDATE preparations SET status='obsolete' WHERE session_id=? AND id!=?", (sid, draft_plan_id))
            db.execute(
                "UPDATE preparations SET status='active', need_version=?, conditions=? WHERE id=?",
                (need['version'], json.dumps(need['conditions'], ensure_ascii=False), draft_plan_id),
            )
            enqueue(db, 'search', draft_plan_id, 50)
            plan = db.execute('SELECT * FROM preparations WHERE id=?', (draft_plan_id,)).fetchone()
        elif draft_row is not None:
            db.execute("UPDATE preparations SET status='obsolete' WHERE id=?", (draft_plan_id,))

    if plan is None:
        old = prior_active if prior_active is not None else repo.latest_active_plan(db, sid)
        first = old is None
        new_topic = bool(draft_info and draft_info.get('new_topic'))
        need_replace = (
            bool(draft_info)
            or (old is not None and old['phase'] == 'clarifying')
            or (bool(selected_items) and (first or old['request_id'] != rid))
        )
        if need_replace:
            topic = (draft_info or {}).get('topic') or (old['topic'] if old else user_message[:200])
            queries = (draft_info or {}).get('queries') or (
                json.loads(old['queries']) if old and not draft_info else [topic + (' ' + user_message[:150] if old else '')]
            )
            clean_queries = [str(q).strip()[:300] for q in queries[:4] if str(q).strip()] or [topic[:300]]
            phase = 'clarifying' if (first and not selected_items and draft_info) or new_topic else 'recommending'
            if first and draft_info and not old:
                phase = 'clarifying'
            carry_completed = (
                old is not None
                and old['status'] == 'completed'
                and not draft_info
                and phase == 'recommending'
            )
            max_rev_row = db.execute('SELECT COALESCE(MAX(revision), 0) FROM preparations WHERE session_id=?', (sid,)).fetchone()
            revision = int(max_rev_row[0]) + 1
            pid = str(uuid4())
            db.execute("UPDATE preparations SET status='obsolete' WHERE session_id=?", (sid,))
            db.execute(
                '''INSERT INTO preparations(
                       id, session_id, request_id, revision, phase, topic, queries,
                       status, error, conditions, generation, expected_need_version, need_version, created
                   ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, '', ?, ?, ?, ?, ?)''',
                (
                    pid,
                    sid,
                    rid,
                    revision,
                    phase,
                    topic[:200],
                    json.dumps(clean_queries, ensure_ascii=False),
                    'completed' if carry_completed else 'active',
                    json.dumps(need['conditions'], ensure_ascii=False),
                    generation,
                    expected_need_version,
                    need['version'],
                    time.time(),
                ),
            )
            if old is not None and not new_topic:
                db.execute(
                    'INSERT OR IGNORE INTO plan_candidates(plan_id, video_id) SELECT ?, video_id FROM plan_candidates WHERE plan_id=?',
                    (pid, old['id']),
                )
            if not carry_completed:
                enqueue(db, 'search', pid, 50)
            plan = db.execute('SELECT * FROM preparations WHERE id=?', (pid,)).fetchone()
        else:
            plan = old

    if plan is None:
        return None

    # 若本轮模型在 respond_to_user 中已明确选出推荐视频，即使同时用 new_topic=True 预取更多新主题视频，
    # 本轮也应直接作为 recommending 提交，不能把模型已选出的就绪推荐清空。
    if selected_items and plan['phase'] == 'clarifying':
        db.execute("UPDATE preparations SET phase='recommending' WHERE id=?", (plan['id'],))
        plan = db.execute('SELECT * FROM preparations WHERE id=?', (plan['id'],)).fetchone()

    chosen = [] if plan['phase'] == 'clarifying' else list(selected_items)[:3]
    for rank, item in enumerate(chosen, start=1):
        vid = item['id']
        if not db.execute('SELECT 1 FROM media_assets WHERE video_id=?', (vid,)).fetchone():
            continue
        db.execute('INSERT OR IGNORE INTO plan_candidates(plan_id, video_id) VALUES (?, ?)', (plan['id'], vid))
        facts = {
            'id': vid,
            'url': item.get('url', ''),
            'title': item.get('title', ''),
            'author': item.get('author', ''),
            'summary': item.get('summary', ''),
            'duration_seconds': item.get('duration_seconds', 0),
            'reason': item.get('reason', ''),
        }
        db.execute(
            '''INSERT OR REPLACE INTO pending_recommendations(plan_id, request_id, video_id, rank, reason, facts)
               VALUES (?, ?, ?, ?, ?, ?)''',
            (plan['id'], rid, vid, rank, item['reason'], json.dumps(facts, ensure_ascii=False)),
        )
        asset_row = db.execute('SELECT state FROM media_assets WHERE video_id=?', (vid,)).fetchone()
        if asset_row and asset_row['state'] != 'ready':
            enqueue(db, 'download', vid, 100)
    repo.cancel_unreferenced_download_jobs(db)
    return plan


def video_public(row, space: str, reason: str = '本地缓存视频') -> dict[str, Any]:
    data = dict(row)
    return {
        'id': data['video_id'],
        'url': data['url'],
        'title': data.get('title') or data['url'],
        'author': data.get('author') or '作者未知',
        'summary': data.get('summary') or '',
        'duration_seconds': data.get('duration', 0),
        'reason': reason,
        'local': True,
        'cache_state': data['state'],
        'category': '视频',
        'level': '',
        'style': '',
        'mark': 'VIDEO',
        'subtitle': '',
        'color': 'mint' if space == 'learning' else 'blue',
    }


def welcome_videos(space: str) -> list[dict[str, Any]]:
    if not enabled():
        return []
    with database(space) as db:
        rows = db.execute(
            "SELECT a.*, v.url FROM media_assets a JOIN videos v ON v.id=a.video_id WHERE a.state='ready' ORDER BY a.video_id"
        ).fetchall()
    videos = []
    for row in rows:
        try:
            asset_path(space, row['relative_path'])
        except StateError:
            continue
        thumbnail = None
        try:
            asset_path(space, row['thumbnail_path'])
            thumbnail = f"/api/spaces/{space}/local-videos/{row['video_id']}/cover"
        except StateError:
            pass
        videos.append({**video_public(row, space), 'thumbnail_url': thumbnail})
    return videos


def visible_videos(db, space: str, items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    if not enabled():
        return items
    visible = []
    for item in items:
        row = db.execute(
            "SELECT a.*, v.url FROM media_assets a JOIN videos v ON v.id=a.video_id WHERE a.video_id=? AND a.state='ready'",
            (item.get('id'),),
        ).fetchone()
        if row:
            try:
                asset_path(space, row['relative_path'])
            except StateError:
                continue
            visible.append({**video_public(row, space, item.get('reason', '本地缓存视频')), **item, 'cache_state': 'ready'})
    return visible


def query_videos(
    space: str,
    query: str = '',
    ready_only: bool = True,
    *,
    conditions: dict[str, Any] | None = None,
    limit: int = 20,
) -> list[dict[str, Any]]:
    conditions = conditions or {}
    limit = max(1, min(20, int(limit)))
    tokens = [tok for tok in query.strip().split() if tok][:8]
    haystack = "lower(a.title||' '||a.summary||' '||v.query||' '||v.url)"
    with database(space) as db:
        base_where = "a.state!='evicted' AND (?=0 OR a.state='ready')"
        base_args: list[Any] = [int(ready_only)]
        maximum = conditions.get('max_duration_seconds', {})
        if maximum.get('state') == 'specified':
            base_where += ' AND a.duration>0 AND a.duration<=?'
            base_args.append(maximum['value'])
        excluded = conditions.get('excluded_terms', {})
        if excluded.get('state') == 'specified':
            for term in excluded['value']:
                base_where += " AND instr(lower(a.title||' '||a.summary||' '||a.author), lower(?))=0"
                base_args.append(term)

        if len(tokens) <= 1:
            token = tokens[0] if tokens else ''
            sql = f"SELECT a.*, v.url FROM media_assets a JOIN videos v ON v.id=a.video_id WHERE {base_where} AND instr({haystack}, lower(?))>0 ORDER BY a.state='ready' DESC, a.last_access DESC LIMIT ?"
            rows = db.execute(sql, [*base_args, token, limit]).fetchall()
            return [video_public(r, space) for r in rows]

        # 多词查询：优先全部命中（AND），若无全命中则按命中词数降序召回
        and_clause = ' AND '.join(f'instr({haystack}, lower(?))>0' for _ in tokens)
        sql_and = f"SELECT a.*, v.url FROM media_assets a JOIN videos v ON v.id=a.video_id WHERE {base_where} AND {and_clause} ORDER BY a.state='ready' DESC, a.last_access DESC LIMIT ?"
        rows = db.execute(sql_and, [*base_args, *tokens, limit]).fetchall()
        if not rows:
            score_expr = ' + '.join(f'(instr({haystack}, lower(?))>0)' for _ in tokens)
            or_clause = ' OR '.join(f'instr({haystack}, lower(?))>0' for _ in tokens)
            sql_or = f"SELECT a.*, v.url FROM media_assets a JOIN videos v ON v.id=a.video_id WHERE {base_where} AND ({or_clause}) ORDER BY ({score_expr}) DESC, a.state='ready' DESC, a.last_access DESC LIMIT ?"
            rows = db.execute(sql_or, [*base_args, *tokens, *tokens, limit]).fetchall()
        return [video_public(r, space) for r in rows]


def ready_asset(space: str, vid: str, touch: bool = False) -> dict[str, Any]:
    with database(space) as db:
        row = db.execute(
            'SELECT a.*, v.url FROM media_assets a JOIN videos v ON v.id=a.video_id WHERE a.video_id=?',
            (vid,),
        ).fetchone()
        if not row or row['state'] != 'ready':
            raise StateError('视频正在准备或已清理，请稍后重试', 409 if row else 404)
        asset_path(space, row['relative_path'])
        if touch:
            db.execute(
                'UPDATE media_assets SET last_access=?, playback_until=max(playback_until, ?) WHERE video_id=?',
                (time.time(), time.time() + 120, vid),
            )
        return dict(row)


def quota(db) -> int:
    row = db.execute('SELECT quota_bytes FROM media_settings WHERE id=1').fetchone()
    return row[0] if row else limits()['quota']


def cache_status(space: str) -> dict[str, Any]:
    with database(space) as db:
        used = db.execute("SELECT coalesce(sum(bytes), 0) FROM media_assets WHERE state='ready'").fetchone()[0]
        reserved = db.execute('SELECT coalesce(sum(reserved), 0) FROM download_jobs WHERE reserved>0').fetchone()[0]
        assets = [
            dict(r)
            for r in db.execute(
                "SELECT video_id, title, state, bytes, duration, pinned, last_access FROM media_assets WHERE state!='evicted' ORDER BY last_access DESC LIMIT 100"
            ).fetchall()
        ]
        jobs = [
            dict(r)
            for r in db.execute(
                'SELECT id, kind, target, status, attempts, progress, error, created, updated FROM download_jobs ORDER BY created DESC, id DESC LIMIT 100'
            ).fetchall()
        ]
        return {'quota_bytes': quota(db), 'used_bytes': used, 'reserved_bytes': reserved, 'assets': assets, 'jobs': jobs}


def set_quota(space: str, quota_bytes: int) -> dict[str, Any]:
    if quota_bytes <= 0:
        raise StateError('缓存配额必须为正整数', 422)
    with database(space) as db:
        db.execute('BEGIN IMMEDIATE')
        used = db.execute("SELECT coalesce(sum(bytes), 0) FROM media_assets WHERE state='ready'").fetchone()[0]
        reserved = db.execute('SELECT coalesce(sum(reserved), 0) FROM download_jobs WHERE reserved>0').fetchone()[0]
        if quota_bytes < used + reserved:
            raise StateError('新配额低于当前已使用与预留空间总量', 409)
        db.execute('INSERT OR REPLACE INTO media_settings(id, quota_bytes) VALUES (1, ?)', (quota_bytes,))
    return {'quota_bytes': quota_bytes, 'used_bytes': used, 'reserved_bytes': reserved}


def reserve(db, space: str, amount: int, exclude: str | None = None) -> None:
    used = db.execute("SELECT coalesce(sum(bytes), 0) FROM media_assets WHERE state='ready'").fetchone()[0]
    reserved = db.execute('SELECT coalesce(sum(reserved), 0) FROM download_jobs WHERE reserved>0').fetchone()[0]
    cap = quota(db)
    rows = db.execute(
        "SELECT * FROM media_assets WHERE state='ready' AND pinned=0 AND playback_until<? AND video_id!=? ORDER BY last_access",
        (time.time(), exclude or ''),
    ).fetchall()
    victims = []
    for row in rows:
        if used + reserved + amount <= cap:
            break
        victims.append(row)
        used -= row['bytes']
    if used + reserved + amount > cap:
        raise StateError('缓存空间不足：请增加配额或取消部分视频保留', 409)
    for row in victims:
        remove_asset(db, space, row)


def _encode_cursor(first: Any, second: str) -> str:
    raw = json.dumps([first, second], separators=(',', ':'))
    return base64.urlsafe_b64encode(raw.encode('utf-8')).decode('ascii')


def _decode_cursor(cursor: str | None):
    if not cursor:
        return None
    try:
        raw = base64.urlsafe_b64decode(cursor.encode('ascii')).decode('utf-8')
        data = json.loads(raw)
        if not isinstance(data, list) or len(data) != 2 or not isinstance(data[1], str):
            raise ValueError('cursor')
        return data[0], data[1]
    except Exception as exc:
        raise StateError('游标参数无效', 422) from exc


def list_download_jobs(space: str, limit: int = 20, cursor: str | None = None) -> dict[str, Any]:
    if not 1 <= limit <= 100:
        raise StateError('limit 必须在 1～100 之间', 422)
    decoded = _decode_cursor(cursor)
    with database(space) as db:
        db.execute('BEGIN')
        if decoded is not None:
            created, jid = decoded
            rows = db.execute(
                '''SELECT * FROM download_jobs
                   WHERE (created < ?) OR (created = ? AND id < ?)
                   ORDER BY created DESC, id DESC
                   LIMIT ?''',
                (created, created, jid, limit + 1),
            ).fetchall()
        else:
            rows = db.execute(
                'SELECT * FROM download_jobs ORDER BY created DESC, id DESC LIMIT ?',
                (limit + 1,),
            ).fetchall()
    items = [dict(r) for r in rows[:limit]]
    next_cursor = _encode_cursor(items[-1]['created'], items[-1]['id']) if len(rows) > limit else None
    return {'items': items, 'next_cursor': next_cursor}


def retry_download_job(space: str, job_id: str) -> dict[str, Any]:
    now = time.time()
    with database(space) as db:
        db.execute('BEGIN IMMEDIATE')
        row = db.execute('SELECT * FROM download_jobs WHERE id=?', (job_id,)).fetchone()
        if not row:
            raise StateError('任务不存在', 404)
        if row['status'] in ('queued', 'running'):
            return dict(row)
        if row['status'] != 'failed' or row['attempts'] >= 3:
            raise StateError('当前任务状态或尝试次数不允许重试', 409)
        if db.execute(
            "SELECT 1 FROM download_jobs WHERE kind=? AND target=? AND status IN ('queued', 'running')",
            (row['kind'], row['target']),
        ).fetchone():
            raise StateError('同一目标已有进行中的任务', 409)
        db.execute(
            "UPDATE download_jobs SET status='queued', owner=NULL, reserved=0, error='', not_before=0, updated=? WHERE id=?",
            (now, job_id),
        )
        if row['kind'] == 'download':
            db.execute("UPDATE media_assets SET state='queued' WHERE video_id=? AND state!='ready'", (row['target'],))
        return dict(db.execute('SELECT * FROM download_jobs WHERE id=?', (job_id,)).fetchone())


def cancel_download_job(space: str, job_id: str) -> dict[str, Any]:
    now = time.time()
    with database(space) as db:
        db.execute('BEGIN IMMEDIATE')
        row = db.execute('SELECT * FROM download_jobs WHERE id=?', (job_id,)).fetchone()
        if not row:
            raise StateError('任务不存在', 404)
        if row['status'] == 'cancelled':
            return dict(row)
        if row['status'] not in ('queued', 'running'):
            raise StateError('仅排队中或运行中的任务可取消', 409)
        db.execute(
            "UPDATE download_jobs SET status='cancelled', owner=NULL, reserved=0, updated=? WHERE id=?",
            (now, job_id),
        )
        if row['kind'] == 'download':
            db.execute(
                "UPDATE media_assets SET state='failed' WHERE video_id=? AND state!='ready'",
                (row['target'],),
            )
        return dict(db.execute('SELECT * FROM download_jobs WHERE id=?', (job_id,)).fetchone())


def list_collections(space: str, limit: int = 20, cursor: str | None = None) -> dict[str, Any]:
    if not 1 <= limit <= 100:
        raise StateError('limit 必须在 1～100 之间', 422)
    decoded = _decode_cursor(cursor)
    with database(space) as db:
        db.execute('BEGIN')
        base_sql = '''SELECT c.video_id, c.created, v.url,
                             COALESCE(a.title, '') AS title,
                             COALESCE(a.author, '') AS author,
                             COALESCE(a.summary, '') AS summary,
                             COALESCE(a.duration, 0) AS duration_seconds,
                             COALESCE(a.state, 'missing') AS cache_state
                      FROM collections c
                      JOIN videos v ON v.id = c.video_id
                      LEFT JOIN media_assets a ON a.video_id = c.video_id'''
        if decoded is not None:
            created, vid = decoded
            rows = db.execute(
                base_sql + ' WHERE (c.created < ?) OR (c.created = ? AND c.video_id < ?) ORDER BY c.created DESC, c.video_id DESC LIMIT ?',
                (created, created, vid, limit + 1),
            ).fetchall()
        else:
            rows = db.execute(
                base_sql + ' ORDER BY c.created DESC, c.video_id DESC LIMIT ?',
                (limit + 1,),
            ).fetchall()
    items = []
    for r in rows[:limit]:
        item = dict(r)
        item['id'] = item['video_id']
        item['title'] = item['title'] or item['url']
        item['author'] = item['author'] or '作者未知'
        item['local'] = item['cache_state'] == 'ready'
        items.append(item)
    next_cursor = _encode_cursor(rows[limit - 1]['created'], rows[limit - 1]['video_id']) if len(rows) > limit else None
    return {'items': items, 'next_cursor': next_cursor}


def set_collection(space: str, video_id: str, collected: bool) -> dict[str, Any]:
    now_ms = int(time.time() * 1000)
    with database(space) as db:
        db.execute('BEGIN IMMEDIATE')
        if not db.execute('SELECT 1 FROM videos WHERE id=?', (video_id,)).fetchone():
            raise StateError('视频不在当前空间中', 404)
        if collected:
            db.execute('INSERT OR IGNORE INTO collections(video_id, created) VALUES (?, ?)', (video_id, now_ms))
            row = db.execute('SELECT created FROM collections WHERE video_id=?', (video_id,)).fetchone()
            return {'video_id': video_id, 'collected': True, 'created': row['created']}
        db.execute('DELETE FROM collections WHERE video_id=?', (video_id,))
        return {'video_id': video_id, 'collected': False, 'created': None}


def claim_job(space: str, owner: str) -> dict[str, Any] | None:
    now = time.time()
    with database(space) as db:
        db.execute('BEGIN IMMEDIATE')
        db.execute(
            "UPDATE download_jobs SET status=CASE WHEN attempts>=3 THEN 'failed' ELSE 'queued' END, owner=NULL, reserved=0, error='上次处理被中断，等待恢复' WHERE status='running' AND lease_until<?",
            (now,),
        )
        db.execute("UPDATE download_jobs SET reserved=0 WHERE status='cancelled' AND lease_until<?", (now,))
        repo.cancel_unreferenced_download_jobs(db)
        db.execute(
            """UPDATE media_assets SET state='failed'
               WHERE state IN ('queued', 'downloading', 'processing')
                 AND NOT EXISTS (
                     SELECT 1 FROM download_jobs j
                     WHERE j.kind='download' AND j.target=media_assets.video_id AND j.status IN ('queued', 'running')
                 )"""
        )
        db.execute(
            """UPDATE preparations SET status='failed', error='视频检索处理中断，请重新提出或细化需求'
               WHERE status='active'
                 AND EXISTS (SELECT 1 FROM download_jobs j WHERE j.kind='search' AND j.target=preparations.id AND j.status='failed')
                 AND NOT EXISTS (SELECT 1 FROM download_jobs j WHERE j.kind='search' AND j.target=preparations.id AND j.status IN ('queued', 'running'))"""
        )
        row = db.execute(
            "SELECT * FROM download_jobs WHERE status='queued' AND not_before<=? ORDER BY priority DESC, created LIMIT 1",
            (now,),
        ).fetchone()
        if not row:
            return None
        amount = limits()['max_file'] * 3 if row['kind'] == 'download' else 0
        try:
            reserve(db, space, amount, row['target'])
        except StateError:
            db.execute("UPDATE download_jobs SET error='缓存空间不足，等待清理', not_before=? WHERE id=?", (now + 30, row['id']))
            return None
        db.execute(
            "UPDATE download_jobs SET status='running', owner=?, lease_until=?, attempts=attempts+1, reserved=?, updated=? WHERE id=?",
            (owner, now + 45, amount, now, row['id']),
        )
        return dict(db.execute('SELECT * FROM download_jobs WHERE id=?', (row['id'],)).fetchone())


def heartbeat(space: str, jid: str, owner: str, progress: float | None = None) -> bool:
    with database(space) as db:
        sql = 'UPDATE download_jobs SET lease_until=?, updated=?'
        args: list[Any] = [time.time() + 45, time.time()]
        if progress is not None:
            sql += ', progress=?'
            args.append(max(0.0, min(1.0, float(progress))))
        cursor = db.execute(sql + " WHERE id=? AND owner=? AND status='running'", (*args, jid, owner))
        return bool(cursor.rowcount)


def finish_job(space: str, job: dict[str, Any], error: str | None = None, retry: bool = True) -> None:
    with database(space) as db:
        current = db.execute('SELECT * FROM download_jobs WHERE id=?', (job['id'],)).fetchone()
        if not current or current['owner'] != job['owner']:
            return
        if current['status'] == 'cancelled':
            db.execute('UPDATE download_jobs SET reserved=0, owner=NULL WHERE id=?', (job['id'],))
            if job['kind'] == 'download':
                db.execute(
                    "UPDATE media_assets SET state='failed' WHERE video_id=? AND state!='ready' AND NOT EXISTS (SELECT 1 FROM download_jobs WHERE kind='download' AND target=? AND status IN ('queued', 'running'))",
                    (job['target'], job['target']),
                )
            return
        if current['status'] != 'running':
            return
        state = 'queued' if error and retry and current['attempts'] < 3 else ('failed' if error else 'succeeded')
        db.execute(
            'UPDATE download_jobs SET status=?, reserved=0, owner=NULL, error=?, not_before=?, updated=?, progress=? WHERE id=?',
            (state, (error or '')[:200], time.time() + min(60, 5 * current['attempts']), time.time(), 0 if error else 1, job['id']),
        )
        if job['kind'] == 'download' and error:
            db.execute(
                "UPDATE media_assets SET state=? WHERE video_id=? AND state!='ready'",
                ('queued' if state == 'queued' else 'failed', job['target']),
            )
        if job['kind'] == 'download' and state == 'failed':
            for plan in db.execute(
                "SELECT p.id FROM preparations p JOIN plan_candidates c ON c.plan_id=p.id WHERE c.video_id=? AND p.status IN ('active', 'completed')",
                (job['target'],),
            ).fetchall():
                active_cnt = db.execute(
                    "SELECT count(*) FROM plan_candidates c JOIN media_assets a ON a.video_id=c.video_id WHERE c.plan_id=? AND a.state IN ('ready', 'queued', 'downloading', 'processing')",
                    (plan['id'],),
                ).fetchone()[0]
                for candidate in db.execute(
                    "SELECT a.video_id FROM plan_candidates c JOIN media_assets a ON a.video_id=c.video_id WHERE c.plan_id=? AND a.state='missing' LIMIT ?",
                    (plan['id'], max(0, limits()['batch'] - active_cnt)),
                ).fetchall():
                    enqueue(db, 'download', candidate['video_id'], 30)
        if job['kind'] == 'search' and error:
            db.execute(
                "UPDATE preparations SET status=?, error=? WHERE id=? AND status='active'",
                ('active' if state == 'queued' else 'failed', (error or '')[:200], job['target']),
            )


def session_preparation(space: str, sid: str, publisher=None) -> dict[str, Any]:
    with database(space) as db:
        db.execute('BEGIN IMMEDIATE')
        require_session(db, sid)
        if publisher is not None:
            publisher(db, space, sid)
        plan = repo.latest_active_plan(db, sid)
        turns = []
        evidence_ids = repo.list_evidence_requests(db, sid)
        for row in db.execute("SELECT payload FROM messages WHERE session_id=? AND role='assistant' ORDER BY id", (sid,)).fetchall():
            payload = json.loads(row['payload'])
            rid = payload.get('request_id')
            turns.append({
                'request_id': rid,
                'videos': visible_videos(db, space, payload.get('videos', [])),
                'has_evidence': rid in evidence_ids,
            })
        return {
            'preparation': public_plan(db, plan) if plan else None,
            'turns': turns,
            'current_need': repo.get_need(db, sid),
        }


class MediaService:
    """P07 媒体管理对外服务门面。"""

    enabled = staticmethod(enabled)
    limits = staticmethod(limits)
    import_video = staticmethod(import_video)
    set_pin = staticmethod(set_pin)
    clear_cache = staticmethod(clear_cache)
    cache_status = staticmethod(cache_status)
    set_quota = staticmethod(set_quota)
    list_download_jobs = staticmethod(list_download_jobs)
    retry_download_job = staticmethod(retry_download_job)
    cancel_download_job = staticmethod(cancel_download_job)
    list_collections = staticmethod(list_collections)
    set_collection = staticmethod(set_collection)
    query_videos = staticmethod(query_videos)
    welcome_videos = staticmethod(welcome_videos)
    ready_asset = staticmethod(ready_asset)
    asset_path = staticmethod(asset_path)
    plan_context = staticmethod(plan_context)
    session_preparation = staticmethod(session_preparation)
