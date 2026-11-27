"""全局模型配置 CRUD 与空间模型选择，密钥仅保存在 0600 权限的 settings.db 中。"""
from typing import Any
from urllib.parse import urlsplit
from uuid import uuid4

from pydantic import BaseModel, Field, field_validator

from ..p09_data_access import SPACES, StateError, settings_database


class ModelConfigInput(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    base_url: str = Field(min_length=1, max_length=500)
    model: str = Field(min_length=1, max_length=120)
    # 留空或省略（None）保留原密钥；显式传空字符串则清除密钥
    api_key: str | None = Field(default=None, max_length=1000)

    @field_validator('name', 'base_url', 'model')
    @classmethod
    def clean(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError('字段不能为空')
        return value

    @field_validator('base_url')
    @classmethod
    def valid_url(cls, value: str) -> str:
        try:
            url = urlsplit(value)
            if url.scheme not in ('http', 'https') or not url.hostname or url.username or url.password or url.fragment or url.query:
                raise ValueError('请填写不含认证信息、查询参数或片段的 HTTP / HTTPS 地址')
            _ = url.port
        except ValueError as exc:
            raise ValueError('API 地址无效') from exc
        return value.rstrip('/')


class SelectionInput(BaseModel):
    config_id: str | None = None


def _public(row) -> dict[str, Any]:
    return {key: row[key] for key in ('id', 'name', 'base_url', 'model')} | {'has_api_key': bool(row['api_key'])}


def list_configs(space_id: str = 'learning') -> dict[str, Any]:
    if space_id not in SPACES:
        raise StateError('空间不存在', 404)
    with settings_database() as db:
        selected = db.execute('SELECT config_id FROM model_selections WHERE space_id=?', (space_id,)).fetchone()
        return {
            'configs': [_public(row) for row in db.execute('SELECT * FROM model_configs ORDER BY rowid').fetchall()],
            'selected_id': selected['config_id'] if selected else None,
        }


def create_config(config: ModelConfigInput) -> dict[str, Any]:
    config_id = str(uuid4())
    with settings_database() as db:
        db.execute(
            'INSERT INTO model_configs(id, name, base_url, model, api_key) VALUES (?, ?, ?, ?, ?)',
            (config_id, config.name, config.base_url, config.model, config.api_key or ''),
        )
        return _public(db.execute('SELECT * FROM model_configs WHERE id=?', (config_id,)).fetchone())


def update_config(config_id: str, config: ModelConfigInput) -> dict[str, Any]:
    with settings_database() as db:
        old = db.execute('SELECT * FROM model_configs WHERE id=?', (config_id,)).fetchone()
        if old is None:
            raise StateError('模型配置不存在', 404)
        secret = old['api_key'] if config.api_key is None else config.api_key
        db.execute(
            'UPDATE model_configs SET name=?, base_url=?, model=?, api_key=? WHERE id=?',
            (config.name, config.base_url, config.model, secret, config_id),
        )
        return _public(db.execute('SELECT * FROM model_configs WHERE id=?', (config_id,)).fetchone())


def delete_config(config_id: str) -> None:
    with settings_database() as db:
        if db.execute('DELETE FROM model_configs WHERE id=?', (config_id,)).rowcount == 0:
            raise StateError('模型配置不存在', 404)


def select_config(space_id: str, config_id: str | None) -> dict[str, Any]:
    if space_id not in SPACES:
        raise StateError('空间不存在', 404)
    with settings_database() as db:
        if config_id is None:
            db.execute('DELETE FROM model_selections WHERE space_id=?', (space_id,))
            return {'space_id': space_id, 'selected_id': None, 'config': None}
        row = db.execute('SELECT * FROM model_configs WHERE id=?', (config_id,)).fetchone()
        if row is None:
            raise StateError('模型配置不存在', 404)
        db.execute('INSERT OR REPLACE INTO model_selections(space_id, config_id) VALUES (?, ?)', (space_id, config_id))
        return {'space_id': space_id, 'selected_id': config_id, 'config': _public(row)}


def selected_config(space_id: str) -> dict[str, Any]:
    if space_id not in SPACES:
        raise StateError('空间不存在', 404)
    with settings_database() as db:
        row = db.execute(
            '''SELECT c.* FROM model_configs c
               JOIN model_selections s ON c.id = s.config_id
               WHERE s.space_id=?''',
            (space_id,),
        ).fetchone()
        if row is None:
            raise StateError('请先点击左上角齿轮，为当前空间选择模型 API。', 409)
        return dict(row)
