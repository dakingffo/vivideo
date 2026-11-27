"""会话条件三态（unknown/specified/unrestricted）、差量合并、修订历史与硬条件过滤。"""
import math
import time
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from ..p09_data_access import StateError, repositories as repo


class Condition(BaseModel):
    model_config = ConfigDict(extra='forbid')
    state: Literal['unknown', 'specified', 'unrestricted']
    value: str | float | list[str] | None = None

    @field_validator('value', mode='before')
    @classmethod
    def reject_boolean(cls, value):
        if isinstance(value, bool):
            raise ValueError('条件值不能是布尔值')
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
            if any(not isinstance(term, str) or not term.strip() or len(term) > 100 for term in field.value):
                raise ValueError('每个排除词为 1～100 字')
            field.value = list(dict.fromkeys(term.strip() for term in field.value))
        return self


def merge_need(current: dict[str, Any], patch: dict[str, Any]) -> dict[str, Any]:
    validated = NeedPatch.model_validate(patch).model_dump(exclude_none=True)
    updated = {**current, 'conditions': dict(current['conditions'])}
    for key, value in validated.items():
        if key == 'pending_question':
            updated[key] = value
        else:
            value.setdefault('value', None)
            updated['conditions'][key] = value
    return updated


def commit_need(db, sid: str, rid: str, draft: dict[str, Any] | None, message: str) -> dict[str, Any]:
    current = repo.get_need(db, sid)
    if not draft:
        return current
    evidence = draft.get('evidence', '')
    if not isinstance(evidence, str) or not evidence.strip() or evidence not in message:
        raise StateError('当前条件变更必须引用本轮用户原话', 422)
    updated = merge_need(current, draft['patch'])
    if updated == current:
        return current
    updated['version'] += 1
    repo.save_need_revision(
        db,
        sid,
        rid,
        updated['version'],
        updated['conditions'],
        updated['pending_question'],
        evidence,
        int(time.time() * 1000),
    )
    return updated


def matches(conditions: dict[str, Any], video: dict[str, Any]) -> bool:
    """只核实可验证的硬条件：未知时长不能当作满足时长上限。"""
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
