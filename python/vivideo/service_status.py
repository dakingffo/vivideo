"""Independent database and provider connectivity checks, without generating tokens."""
import asyncio
import hashlib
import json
import time

from fastapi import APIRouter

from . import storage
from .model_configs import Space, database as settings_database
from .model_gateway import ModelGateway

router = APIRouter()
_cache = {}


def read_state(space):
    database_status = {'state': 'connected'}
    config = None
    try:
        with settings_database() as db:
            row = db.execute('''SELECT c.* FROM model_configs c JOIN model_selections s
                ON c.id=s.config_id WHERE s.space_id=?''', (space,)).fetchone()
            config = dict(row) if row else None
        with storage.database(space) as db:
            db.execute('SELECT COUNT(*) FROM sessions').fetchone()
            db.execute('SELECT COUNT(*) FROM videos').fetchone()
    except Exception:
        database_status = {'state': 'disconnected'}
    return database_status, config


def fingerprint(config):
    return hashlib.sha256(json.dumps([str(storage.data_root()), config], sort_keys=True).encode()).hexdigest()



async def probe_model(config):
    if not config:
        return {'state': 'unconfigured'}
    key = fingerprint(config)
    cached = _cache.get(key)
    if cached and cached[0] > time.monotonic():
        return cached[1]
    result = await ModelGateway(config).probe()
    if len(_cache) >= 256:
        _cache.clear()
    _cache[key] = (time.monotonic() + 60, result)
    return result


@router.get('/api/service-status')
async def service_status(space_id: Space = 'learning'):
    db, config = await asyncio.to_thread(read_state, space_id)
    return {'database': db, 'model_api': await probe_model(config)}
