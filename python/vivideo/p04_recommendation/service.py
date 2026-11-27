"""P04 推荐服务：候选检索（<=20）、模型输出校验（<=3）及推荐依据快照生成。"""
import json
import os
import time
from typing import Any

from ..p07_media import query_videos as media_query_videos
from ..p09_data_access import StateError, database, repositories as repo, require_session
from .conditions import matches


def result_limit() -> int:
    return max(1, min(10, int(os.getenv('VIVIDEO_RESULT_LIMIT', '3'))))


class RecommendationService:
    """V1.4 表 3-6 对应的 RecommendationService。"""

    @staticmethod
    def query_videos(
        space: str,
        query: str = '',
        ready_only: bool = False,
        *,
        conditions: dict[str, Any] | None = None,
        limit: int = 20,
    ) -> list[dict[str, Any]]:
        capped = max(1, min(20, int(limit)))
        rows = media_query_videos(space, query, ready_only=ready_only, conditions=conditions, limit=capped)
        if conditions:
            rows = [row for row in rows if matches(conditions, row)]
        return rows[:capped]

    @staticmethod
    def validate_items(
        items: list[dict[str, Any]],
        catalog: dict[str, dict[str, Any]],
        conditions: dict[str, Any],
        blocked_ids: set[str],
        space: str = 'learning',
    ) -> list[dict[str, Any]]:
        """校验模型选择的推荐条目归属、唯一性、数量上限及可核实硬条件，并从库内候选补全事实字段。"""
        limit = result_limit()
        validated: list[dict[str, Any]] = []
        seen: set[str] = set()
        for item in items:
            vid = item.get('video_id')
            reason = str(item.get('reason') or '').strip()
            if not vid or vid not in catalog:
                raise StateError('推荐必须引用真实搜索结果或空间 DB 中的视频 ID', 422)
            if not reason or len(reason) > 500:
                raise StateError('推荐理由长度须在 1～500 字之间', 422)
            if vid in blocked_ids or vid in seen:
                continue
            seen.add(vid)
            row = catalog[vid]
            if not matches(conditions, row):
                continue
            validated.append({
                'id': vid,
                'url': row['url'],
                'title': row.get('title') or row['url'],
                'summary': row.get('summary', ''),
                'reason': reason,
                'author': row.get('author') or '作者未知',
                'duration_seconds': row.get('duration_seconds', 0),
                'category': '视频',
                'level': '',
                'style': '',
                'mark': 'VIDEO',
                'subtitle': '',
                'color': 'mint' if space == 'learning' else 'blue',
            })
            if len(validated) >= limit:
                break
        return validated

    @staticmethod
    def create_evidence(db, sid: str, rid: str, need: dict[str, Any], context: dict[str, Any] | None = None) -> None:
        context = context or {}
        public = {key: context[key] for key in ('preferences', 'feedback', 'blocked_video_ids', 'model') if key in context}
        db.execute(
            '''INSERT OR IGNORE INTO recommendation_evidence(
                   request_id, session_id, need_version, conditions, context, created
               ) VALUES (?, ?, ?, ?, ?, ?)''',
            (
                rid,
                sid,
                need['version'],
                json.dumps(need['conditions'], ensure_ascii=False),
                json.dumps(public, ensure_ascii=False),
                int(time.time() * 1000),
            ),
        )
        if context.get('candidates'):
            RecommendationService.observe_candidates(db, rid, 'turn', context['candidates'])

    @staticmethod
    def observe_candidates(db, rid: str, stage: str, candidates: list[dict[str, Any]], model: dict[str, Any] | None = None) -> None:
        row = db.execute('SELECT observations FROM recommendation_evidence WHERE request_id=?', (rid,)).fetchone()
        if not row:
            return
        fields = ('id', 'url', 'title', 'author', 'summary', 'duration_seconds', 'cache_state')
        facts = [{key: item[key] for key in fields if key in item} for item in candidates[:100]]
        observations = json.loads(row['observations'])
        observation: dict[str, Any] = {'stage': stage, 'created': int(time.time() * 1000), 'candidates': facts}
        if model:
            observation['model'] = {key: model[key] for key in ('config_id', 'model') if key in model}
        observations.append(observation)
        db.execute(
            'UPDATE recommendation_evidence SET observations=? WHERE request_id=?',
            (json.dumps(observations, ensure_ascii=False), rid),
        )

    @staticmethod
    def freeze_items(db, rid: str, items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        evidence_row = db.execute('SELECT observations FROM recommendation_evidence WHERE request_id=?', (rid,)).fetchone()
        if not evidence_row:
            return items
        candidates = {
            candidate['id']: candidate
            for observation in json.loads(evidence_row['observations'])
            for candidate in observation['candidates']
            if candidate.get('id')
        }
        pending_ranks = {
            row['video_id']: row['rank']
            for row in db.execute(
                'SELECT video_id, rank FROM pending_recommendations WHERE request_id=? ORDER BY rank',
                (rid,),
            ).fetchall()
        }
        used_ranks = {
            row['rank']
            for row in db.execute('SELECT rank FROM recommendation_items WHERE request_id=?', (rid,)).fetchall()
        }
        frozen: list[dict[str, Any]] = []
        now_ms = int(time.time() * 1000)
        limit = result_limit()
        for item in items:
            existing_row = db.execute(
                'SELECT facts FROM recommendation_items WHERE request_id=? AND video_id=?',
                (rid, item['id']),
            ).fetchone()
            if existing_row is not None:
                frozen.append(json.loads(existing_row['facts']))
                continue
            if len(used_ranks) >= limit:
                break
            preferred_rank = pending_ranks.get(item['id'])
            if preferred_rank is None or preferred_rank in used_ranks or not 1 <= preferred_rank <= limit:
                preferred_rank = next((r for r in range(1, limit + 1) if r not in used_ranks), None)
            if preferred_rank is None:
                break
            facts = dict(item)
            candidate = candidates.get(item['id'], {})
            for key in ('url', 'title', 'author', 'summary'):
                if candidate.get(key):
                    facts[key] = candidate[key]
            if candidate.get('cache_state') == 'ready' and (candidate.get('duration_seconds') or 0) > 0:
                facts['duration_seconds'] = candidate['duration_seconds']
            db.execute(
                'INSERT OR IGNORE INTO recommendation_items(request_id, video_id, rank, facts, created) VALUES (?, ?, ?, ?, ?)',
                (rid, item['id'], preferred_rank, json.dumps(facts, ensure_ascii=False), now_ms),
            )
            saved = db.execute(
                'SELECT facts FROM recommendation_items WHERE request_id=? AND video_id=?',
                (rid, item['id']),
            ).fetchone()
            if saved is not None:
                used_ranks.add(preferred_rank)
                frozen.append(json.loads(saved['facts']))
        return frozen

    @staticmethod
    def get_evidence(space: str, sid: str, rid: str) -> dict[str, Any]:
        with database(space) as db:
            db.execute('BEGIN')
            require_session(db, sid)
            record = repo.get_evidence_record(db, sid, rid)
            if record is None:
                raise StateError('本轮没有推荐依据记录', 404)
            return record
