"""晚到媒体按预留 rank（1..3）短事务补位发布：不二次调用模型、不改写既有首次展示事实。"""
import json
import time

from ..p06_feedback import FeedbackService
from ..p07_media import public_plan, video_public
from ..p09_data_access import StateError, ensure_space_path, repositories as repo
from .conditions import matches
from .service import RecommendationService, result_limit


def publish_ready_recommendations(db, space: str, sid: str) -> None:
    """复核当前 active/completed 计划、会话墓碑、版本与代次后，按预留 rank 补齐已就绪条目。"""
    session = db.execute('SELECT deleted FROM sessions WHERE id=?', (sid,)).fetchone()
    if not session or session['deleted']:
        return
    plan = repo.latest_active_plan(db, sid)
    if not plan or plan['phase'] == 'clarifying':
        return
    rids = [
        r[0]
        for r in db.execute('SELECT DISTINCT request_id FROM pending_recommendations WHERE plan_id=?', (plan['id'],)).fetchall()
    ]
    limit = result_limit()
    for rid in rids:
        request = db.execute("SELECT * FROM requests WHERE id=? AND session_id=? AND status='complete'", (rid, sid)).fetchone()
        if not request:
            continue
        attempt = repo.get_request_attempt(db, rid)
        if plan['generation'] is not None and attempt and attempt['generation'] != plan['generation']:
            continue
        record = db.execute('SELECT * FROM recommendation_evidence WHERE request_id=? AND session_id=?', (rid, sid)).fetchone()
        if record and plan['need_version'] is not None and record['need_version'] != plan['need_version']:
            continue

        need = repo.get_need(db, sid)
        conditions = json.loads(record['conditions']) if record else need['conditions']
        context = json.loads(record['context']) if record else {}
        if record:
            feedback = context.get('feedback', [])
            blocked = set(context.get('blocked_video_ids', [i['video_id'] for i in feedback if i['kind'] == 'dislike']))
        else:
            summary = FeedbackService.build_feedback_summary(db, sid, bool(request['personalized']))
            blocked = set(summary['blocked_video_ids'])

        rows = db.execute(
            """SELECT a.*, v.url, c.rank, c.reason, c.facts
               FROM pending_recommendations c
               JOIN media_assets a ON a.video_id = c.video_id
               JOIN videos v ON v.id = a.video_id
               WHERE c.plan_id=? AND c.request_id=? AND a.state='ready'
               ORDER BY c.rank""",
            (plan['id'], rid),
        ).fetchall()

        ready_candidates: list[dict] = []
        for r in rows:
            try:
                ensure_space_path(space, r['relative_path'])
            except StateError:
                continue
            if r['video_id'] in blocked or not matches(conditions, dict(r)):
                continue
            ready_candidates.append(video_public(r, space, r['reason']))

        if not ready_candidates:
            continue

        if record:
            RecommendationService.observe_candidates(db, rid, 'late_ready', ready_candidates)
        frozen = RecommendationService.freeze_items(db, rid, ready_candidates[:limit])
        # 读取完整的有序已就绪条目（保持 rank 顺序，不按下载完成先后重排）
        all_rows = db.execute(
            'SELECT facts FROM recommendation_items WHERE request_id=? ORDER BY rank LIMIT ?',
            (rid, limit),
        ).fetchall()
        ordered_items = [json.loads(item['facts']) for item in all_rows] if all_rows else frozen

        result = json.loads(request['result'])
        result['videos'] = ordered_items
        result['preparation'] = public_plan(db, plan)
        encoded = json.dumps(result, ensure_ascii=False)
        if encoded == request['result']:
            continue
        db.execute('UPDATE requests SET result=? WHERE id=?', (encoded, rid))
        message = db.execute(
            "SELECT id, payload FROM messages WHERE session_id=? AND role='assistant' AND json_extract(payload, '$.request_id')=?",
            (sid, rid),
        ).fetchone()
        if message:
            payload = {**json.loads(message['payload']), **result}
            db.execute('UPDATE messages SET payload=? WHERE id=?', (json.dumps(payload, ensure_ascii=False), message['id']))
