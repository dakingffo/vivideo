"""Validated conversation state, explicit feedback and recommendation evidence.

All write helpers take the caller's connection: a successful turn commits its
state, evidence, messages and response together. No model or network I/O here.
"""
import json
import math
import os
import time
from typing import Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


SCHEMA = '''
CREATE TABLE IF NOT EXISTS session_needs (
 session_id TEXT PRIMARY KEY REFERENCES sessions(id), version INTEGER NOT NULL DEFAULT 0,
 conditions TEXT NOT NULL DEFAULT '{}', pending_question TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS need_revisions (
 session_id TEXT NOT NULL REFERENCES sessions(id), version INTEGER NOT NULL,
 request_id TEXT NOT NULL REFERENCES requests(id), conditions TEXT NOT NULL,
 pending_question TEXT NOT NULL, evidence TEXT NOT NULL, created INTEGER NOT NULL,
 PRIMARY KEY(session_id,version)
);
CREATE TABLE IF NOT EXISTS request_attempts (
 request_id TEXT PRIMARY KEY REFERENCES requests(id), generation INTEGER NOT NULL,
 need_version INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS video_feedback (
 video_id TEXT PRIMARY KEY REFERENCES videos(id), kind TEXT NOT NULL CHECK(kind IN ('like','dislike')),
 source_session_id TEXT REFERENCES sessions(id), updated INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS feedback_events (
 id TEXT PRIMARY KEY, video_id TEXT NOT NULL REFERENCES videos(id),
 kind TEXT NOT NULL CHECK(kind IN ('like','dislike','clear')),
 session_id TEXT REFERENCES sessions(id), created INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS recommendation_evidence (
 request_id TEXT PRIMARY KEY REFERENCES requests(id), session_id TEXT NOT NULL REFERENCES sessions(id),
 need_version INTEGER NOT NULL, conditions TEXT NOT NULL, context TEXT NOT NULL,
 observations TEXT NOT NULL DEFAULT '[]', created INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS recommendation_items (
 request_id TEXT NOT NULL REFERENCES recommendation_evidence(request_id) ON DELETE CASCADE,
 video_id TEXT NOT NULL REFERENCES videos(id), rank INTEGER NOT NULL CHECK(rank>0),
 facts TEXT NOT NULL, created INTEGER NOT NULL,
 PRIMARY KEY(request_id,video_id), UNIQUE(request_id,rank)
);
CREATE INDEX IF NOT EXISTS idx_feedback_updated ON video_feedback(updated DESC);
CREATE INDEX IF NOT EXISTS idx_evidence_session ON recommendation_evidence(session_id,created);
'''


class Condition(BaseModel):
    model_config = ConfigDict(extra='forbid')
    state: Literal['unknown', 'specified', 'unrestricted']
    value: str | float | list[str] | None = None

    @field_validator('value', mode='before')
    @classmethod
    def reject_boolean(cls, value):
        if isinstance(value, bool):raise ValueError('条件值不能是布尔值')
        return value

    @model_validator(mode='after')
    def state_value(self):
        if (self.state == 'specified') != (self.value is not None):
            raise ValueError('specified 需要提供 value；unknown/unrestricted 的 value 必须为空')
        return self


class NeedPatch(BaseModel):
    model_config = ConfigDict(extra='forbid')
    topic: Condition | None = None
    max_duration_seconds: Condition | None = None
    excluded_terms: Condition | None = None
    difficulty: Condition | None = None
    style: Condition | None = None
    pending_question: str | None = Field(default=None, max_length=500)

    @model_validator(mode='after')
    def field_values(self):
        for name in ('topic', 'difficulty', 'style'):
            field = getattr(self, name)
            if field and field.state == 'specified':
                if not isinstance(field.value, str) or not field.value.strip() or len(field.value) > 200:
                    raise ValueError(f'{name} 必须是 1～200 字的文本')
                field.value = field.value.strip()
        field = self.max_duration_seconds
        if field and field.state == 'specified':
            if isinstance(field.value, (str, list, bool)) or not math.isfinite(field.value) or not 0 < field.value <= 604800:
                raise ValueError('时长上限必须是正数秒，最多七天')
        field = self.excluded_terms
        if field and field.state == 'specified':
            if not isinstance(field.value, list) or not 1 <= len(field.value) <= 20:
                raise ValueError('排除项必须包含 1～20 个词')
            if any(not term.strip() or len(term) > 100 for term in field.value):
                raise ValueError('每个排除词为 1～100 字')
            field.value = list(dict.fromkeys(term.strip() for term in field.value))
        return self


def result_limit():
    return max(1, min(10, int(os.getenv('VIVIDEO_RESULT_LIMIT', '3'))))


def get_need(db, sid):
    row = db.execute('SELECT * FROM session_needs WHERE session_id=?', (sid,)).fetchone()
    return {'version': row['version'], 'conditions': json.loads(row['conditions']),
            'pending_question': row['pending_question']} if row else {
                'version': 0, 'conditions': {}, 'pending_question': ''}


def merge_need(current, patch):
    patch = NeedPatch.model_validate(patch).model_dump(exclude_none=True)
    updated = {**current, 'conditions': dict(current['conditions'])}
    for key, value in patch.items():
        if key == 'pending_question':
            updated[key] = value
        else:
            value.setdefault('value', None)
            updated['conditions'][key] = value
    return updated


def commit_need(db, sid, rid, draft, message):
    from .storage import StateError
    current = get_need(db, sid)
    if not draft:
        return current
    evidence = draft.get('evidence', '')
    if not isinstance(evidence, str) or not evidence.strip() or evidence not in message:
        raise StateError('当前条件变更必须引用本轮用户原话', 422)
    updated = merge_need(current, draft['patch'])
    if updated == current:
        return current
    updated['version'] += 1
    raw = json.dumps(updated['conditions'], ensure_ascii=False)
    db.execute('''INSERT INTO session_needs VALUES (?,?,?,?) ON CONFLICT(session_id)
        DO UPDATE SET version=excluded.version,conditions=excluded.conditions,pending_question=excluded.pending_question''',
        (sid, updated['version'], raw, updated['pending_question']))
    db.execute('INSERT INTO need_revisions VALUES (?,?,?,?,?,?,?)',
        (sid, updated['version'], rid, raw, updated['pending_question'], evidence, int(time.time()*1000)))
    return updated


def matches(conditions, video):
    """Only enforce facts we can verify; unknown duration cannot meet a limit."""
    maximum = conditions.get('max_duration_seconds', {})
    if maximum.get('state') == 'specified':
        duration = video.get('duration_seconds', video.get('duration', 0)) or 0
        if not isinstance(duration, (int, float)) or not math.isfinite(duration) or not 0 < duration <= maximum['value']:
            return False
    excluded = conditions.get('excluded_terms', {})
    if excluded.get('state') == 'specified':
        text = ' '.join(str(video.get(key) or '') for key in ('title', 'summary', 'author')).casefold()
        if any(term.casefold() in text for term in excluded['value']):
            return False
    return True


def feedback_rows(db, sid=None):
    query = '''SELECT f.*,v.url,COALESCE(a.title,'') AS title FROM video_feedback f
        JOIN videos v ON v.id=f.video_id LEFT JOIN media_assets a ON a.video_id=v.id'''
    return [dict(row) for row in db.execute(query + (' WHERE source_session_id=?' if sid else '') +
        ' ORDER BY f.updated DESC', (sid,) if sid else ())]


def list_feedback(space, sid=None):
    from .storage import database
    with database(space) as db:
        return feedback_rows(db, sid)


def set_feedback(space, vid, kind, sid=None):
    from .storage import database, require_session, StateError
    if kind not in ('like', 'dislike', None):
        raise StateError('反馈类型无效', 422)
    with database(space) as db:
        db.execute('BEGIN IMMEDIATE')
        if not db.execute('SELECT 1 FROM videos WHERE id=?', (vid,)).fetchone():
            raise StateError('视频不在当前空间中', 404)
        if sid:
            require_session(db, sid)
        old = db.execute('SELECT kind FROM video_feedback WHERE video_id=?', (vid,)).fetchone()
        if (old['kind'] if old else None) != kind:
            now = int(time.time()*1000)
            if kind is None:
                db.execute('DELETE FROM video_feedback WHERE video_id=?', (vid,))
            else:
                db.execute('''INSERT INTO video_feedback VALUES (?,?,?,?) ON CONFLICT(video_id)
                    DO UPDATE SET kind=excluded.kind,source_session_id=excluded.source_session_id,updated=excluded.updated''',
                    (vid, kind, sid, now))
            db.execute('INSERT INTO feedback_events VALUES (?,?,?,?,?)', (str(uuid4()), vid, kind or 'clear', sid, now))
        return {'video_id': vid, 'kind': kind}


def create_evidence(db, sid, rid, need, context=None):
    # Explicit allowlist: never persist API keys or private provider protocols.
    context = context or {}
    public = {key: context[key] for key in ('preferences', 'feedback', 'blocked_video_ids', 'model') if key in context}
    db.execute('INSERT OR IGNORE INTO recommendation_evidence(request_id,session_id,need_version,conditions,context,created) VALUES (?,?,?,?,?,?)',
        (rid, sid, need['version'], json.dumps(need['conditions'], ensure_ascii=False),
         json.dumps(public, ensure_ascii=False), int(time.time()*1000)))
    if context.get('candidates'):
        observe_candidates(db, rid, 'turn', context['candidates'])


def observe_candidates(db, rid, stage, candidates, model=None):
    row = db.execute('SELECT observations FROM recommendation_evidence WHERE request_id=?', (rid,)).fetchone()
    if not row:
        return
    fields = ('id', 'url', 'title', 'author', 'summary', 'duration_seconds', 'cache_state')
    facts = [{key: item[key] for key in fields if key in item} for item in candidates[:100]]
    observations = json.loads(row['observations'])
    observation={'stage': stage, 'created': int(time.time()*1000), 'candidates': facts}
    if model:observation['model']={key:model[key] for key in ('config_id','model') if key in model}
    observations.append(observation)
    db.execute('UPDATE recommendation_evidence SET observations=? WHERE request_id=?',
        (json.dumps(observations, ensure_ascii=False), rid))


def freeze_items(db, rid, items):
    evidence_row=db.execute('SELECT observations FROM recommendation_evidence WHERE request_id=?', (rid,)).fetchone()
    if not evidence_row:
        return items
    candidates={candidate['id']:candidate for observation in json.loads(evidence_row['observations'])
                for candidate in observation['candidates'] if candidate.get('id')}
    selected = [row[0] for row in db.execute('SELECT video_id FROM pending_recommendations WHERE request_id=? ORDER BY rowid', (rid,))]
    ranks = {vid: index+1 for index, vid in enumerate(selected)}
    frozen = []
    for index, item in enumerate(items):
        facts=dict(item)
        candidate=candidates.get(item['id'],{})
        for key in ('url','title','author','summary'):
            if candidate.get(key):facts[key]=candidate[key]
        if candidate.get('cache_state')=='ready' and (candidate.get('duration_seconds') or 0)>0:
            facts['duration_seconds']=candidate['duration_seconds']
        db.execute('INSERT OR IGNORE INTO recommendation_items VALUES (?,?,?,?,?)',
            (rid, item['id'], ranks.get(item['id'], index+1), json.dumps(facts, ensure_ascii=False), int(time.time()*1000)))
        row = db.execute('SELECT facts FROM recommendation_items WHERE request_id=? AND video_id=?', (rid, item['id'])).fetchone()
        if row:
            frozen.append(json.loads(row['facts']))
    return frozen


def evidence(space, sid, rid):
    from .storage import database, require_session, StateError
    with database(space) as db:
        db.execute('BEGIN')
        require_session(db, sid)
        row = db.execute('SELECT * FROM recommendation_evidence WHERE request_id=? AND session_id=?', (rid, sid)).fetchone()
        if not row:
            raise StateError('本轮没有推荐依据记录', 404)
        result = dict(row)
        for key in ('conditions', 'context', 'observations'):
            result[key] = json.loads(result[key])
        result['items'] = [dict(rank=item['rank'], created=item['created'], facts=json.loads(item['facts']))
            for item in db.execute('SELECT * FROM recommendation_items WHERE request_id=? ORDER BY rank', (rid,))]
        return result
