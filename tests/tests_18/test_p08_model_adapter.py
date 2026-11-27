"""P08 模型适配包单元测试：settings.db 配置隔离/密钥脱敏、ModelGateway 请求协议与 probe。"""
import asyncio
import json
import sys
from pathlib import Path

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'python'))

from vivideo.p08_model_adapter import (
    ModelConfigInput,
    ModelGateway,
    ModelGatewayError,
    create_config,
    delete_config,
    list_configs,
    select_config,
    selected_config,
    update_config,
    usage_observer,
)
from vivideo.p09_data_access import StateError


def test_model_config_crud_and_space_selection(tmp_path, monkeypatch):
    monkeypatch.setenv('VIVIDEO_DATA_DIR', str(tmp_path))
    created = create_config(ModelConfigInput(name='DS', base_url='https://api.deepseek.com/', model='deepseek-flash', api_key='sk-secret'))
    assert 'api_key' not in created
    assert created['has_api_key'] is True
    assert created['base_url'] == 'https://api.deepseek.com'

    select_config('learning', created['id'])
    assert list_configs('learning')['selected_id'] == created['id']
    assert list_configs('roaming')['selected_id'] is None
    assert selected_config('learning')['api_key'] == 'sk-secret'

    # 省略 api_key 保留旧密钥；显式空串清空密钥
    update_config(created['id'], ModelConfigInput(name='DS2', base_url='https://api.deepseek.com', model='deepseek-flash'))
    assert selected_config('learning')['api_key'] == 'sk-secret'
    update_config(created['id'], ModelConfigInput(name='DS2', base_url='https://api.deepseek.com', model='deepseek-flash', api_key=''))
    assert selected_config('learning')['api_key'] == ''

    with pytest.raises(StateError) as exc:
        select_config('learning', 'missing-id')
    assert exc.value.status == 404

    delete_config(created['id'])
    with pytest.raises(StateError) as exc2:
        selected_config('learning')
    assert exc2.value.status == 409


def test_gateway_complete_protocol_and_probe(monkeypatch):
    captured = {}

    class FakeResponse:
        def __init__(self, status_code, body):
            self.status_code = status_code
            self._body = body
            self.is_error = status_code >= 400

        def json(self):
            return self._body

    class FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def post(self, url, headers=None, json=None):
            captured['url'] = url
            captured['headers'] = headers
            captured['json'] = json
            return FakeResponse(
                200,
                {
                    'choices': [{'message': {'role': 'assistant', 'content': 'ok'}}],
                    'usage': {'prompt_tokens': 100, 'prompt_cache_hit_tokens': 60, 'prompt_cache_miss_tokens': 40, 'completion_tokens': 20},
                },
            )

        async def get(self, url, headers=None):
            return FakeResponse(200, {'data': [{'id': 'deepseek-flash'}]})

    monkeypatch.setattr(httpx, 'AsyncClient', FakeClient)
    gateway = ModelGateway({'base_url': 'https://api.deepseek.com', 'model': 'deepseek-flash', 'api_key': 'sk-test'})
    stats = []
    token = usage_observer.set(stats.append)
    try:
        msg = asyncio.run(gateway.complete([{'role': 'user', 'content': 'hi'}], [], timeout=10, max_tokens=2400))
    finally:
        usage_observer.reset(token)

    assert msg['content'] == 'ok'
    assert captured['url'] == 'https://api.deepseek.com/chat/completions'
    assert captured['json']['stream'] is False
    assert captured['json']['thinking'] == {'type': 'disabled'}
    assert captured['json']['tool_choice'] == 'auto'
    assert stats == [{'input_tokens': 100, 'cached_tokens': 60, 'miss_tokens': 40, 'output_tokens': 20}]

    probe = asyncio.run(gateway.probe())
    assert probe == {'state': 'connected', 'verified_by': 'models'}

    # 429 映射为 503，401 映射为 502
    class ErrorClient(FakeClient):
        def __init__(self, code):
            self.code = code

        async def post(self, url, headers=None, json=None):
            return FakeResponse(self.code, {})

    monkeypatch.setattr(httpx, 'AsyncClient', lambda *a, **k: ErrorClient(429))
    with pytest.raises(ModelGatewayError) as exc:
        asyncio.run(gateway.complete([], [], timeout=10))
    assert exc.value.status == 503
