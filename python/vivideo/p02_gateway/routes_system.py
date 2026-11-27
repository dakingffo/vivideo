"""P02 系统路由：模型配置、空间选择、健康检查与依赖状态探测。"""
import asyncio
import hashlib
import json
import time

from fastapi import APIRouter

from ..p08_model_adapter import (
    ModelConfigInput,
    ModelGateway,
    SelectionInput,
    create_config,
    delete_config,
    list_configs,
    select_config,
    update_config,
)
from ..p09_data_access import database, data_root, settings_database
from .zmq_client import Space, worker_request, zmq_mode

router = APIRouter()
_probe_cache: dict[str, tuple[float, dict]] = {}


def _read_service_state(space: str):
    database_status = {'state': 'connected'}
    config = None
    try:
        with settings_database() as db:
            row = db.execute(
                '''SELECT c.* FROM model_configs c
                   JOIN model_selections s ON c.id = s.config_id
                   WHERE s.space_id=?''',
                (space,),
            ).fetchone()
            config = dict(row) if row else None
        with database(space) as db:
            db.execute('SELECT COUNT(*) FROM sessions').fetchone()
            db.execute('SELECT COUNT(*) FROM videos').fetchone()
    except Exception:
        database_status = {'state': 'disconnected'}
    return database_status, config


def _fingerprint(config: dict) -> str:
    return hashlib.sha256(json.dumps([str(data_root()), config], sort_keys=True).encode()).hexdigest()


async def _probe_model(config: dict | None) -> dict:
    if not config:
        return {'state': 'unconfigured'}
    key = _fingerprint(config)
    cached = _probe_cache.get(key)
    if cached and cached[0] > time.monotonic():
        return cached[1]
    result = await ModelGateway(config).probe()
    if len(_probe_cache) >= 256:
        _probe_cache.clear()
    _probe_cache[key] = (time.monotonic() + 60, result)
    return result


@router.get('/api/model-configs')
def api_list_configs(space_id: Space = 'learning'):
    return list_configs(space_id)


@router.post('/api/model-configs', status_code=201)
def api_create_config(config: ModelConfigInput):
    return create_config(config)


@router.put('/api/model-configs/{config_id}')
def api_update_config(config_id: str, config: ModelConfigInput):
    return update_config(config_id, config)


@router.delete('/api/model-configs/{config_id}', status_code=204)
def api_delete_config(config_id: str):
    delete_config(config_id)


@router.put('/api/spaces/{space_id}/model-selection')
def api_select_config(space_id: Space, selection: SelectionInput):
    return select_config(space_id, selection.config_id)


@router.get('/api/health')
async def health():
    connected = False
    mode = zmq_mode()
    if mode == 'zmq':
        try:
            connected = (await worker_request({'action': 'ping'}, timeout=1))['status'] == 'ok'
        except Exception:
            pass
    return {'status': 'ok', 'mode': mode, 'transport': 'zmq', 'backend_connected': connected}


@router.get('/api/service-status')
async def service_status(space_id: Space = 'learning'):
    db_status, config = await asyncio.to_thread(_read_service_state, space_id)
    return {'database': db_status, 'model_api': await _probe_model(config)}
