"""Chat Completions 协议适配器：非流式、非思考默认参数、超时预算与用量观察。"""
import asyncio
from contextvars import ContextVar
from typing import Any

import httpx

from ..p09_data_access import ServiceError

usage_observer = ContextVar('vivideo_model_usage_observer', default=None)


def cache_usage(body: dict[str, Any]) -> dict[str, int]:
    usage = body.get('usage')
    if not isinstance(usage, dict):
        return {}
    details = usage.get('prompt_tokens_details')
    cached = usage.get('prompt_cache_hit_tokens')
    if cached is None and isinstance(details, dict):
        cached = details.get('cached_tokens')
    stats = {
        'input_tokens': usage.get('prompt_tokens'),
        'cached_tokens': cached,
        'miss_tokens': usage.get('prompt_cache_miss_tokens'),
        'output_tokens': usage.get('completion_tokens'),
    }
    return {name: value for name, value in stats.items() if type(value) is int and value >= 0}


class ModelGatewayError(ServiceError):
    """外部模型调用失败、限流或超时异常。"""


class ModelGateway:
    """封装外部 LLM HTTP 请求、Bearer 认证、错误转换与 /models 连通性探测。"""

    def __init__(self, config: dict[str, Any]):
        self.base_url = str(config['base_url']).rstrip('/')
        self.model = str(config['model'])
        self.headers = {'Authorization': 'Bearer ' + config['api_key']} if config.get('api_key') else {}

    async def complete(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        *,
        timeout: float,
        max_tokens: int = 2400,
    ) -> dict[str, Any]:
        if timeout <= 0:
            raise ModelGatewayError('本轮处理预算已用尽，请稍后重试。', 504)
        payload = {
            'model': self.model,
            'messages': messages,
            'tools': tools,
            'tool_choice': 'auto',
            'max_tokens': max_tokens,
            'stream': False,
            'thinking': {'type': 'disabled'},
        }
        try:
            async with asyncio.timeout(timeout):
                async with httpx.AsyncClient(timeout=httpx.Timeout(timeout, connect=min(10, timeout))) as client:
                    response = await client.post(self.base_url + '/chat/completions', headers=self.headers, json=payload)
            if response.status_code in (401, 403):
                raise ModelGatewayError('模型 API 认证失败，请检查当前配置的密钥。', 502)
            if response.status_code == 429:
                raise ModelGatewayError('模型服务限流或额度不足，请稍后重试。', 503)
            if response.is_error:
                raise ModelGatewayError(
                    f'模型 API 返回 HTTP {response.status_code}，请检查地址、模型名称及工具调用支持。',
                    502,
                )
            body = response.json()
            message = body['choices'][0]['message']
            if not isinstance(message, dict):
                raise ValueError('message')
            if (observer := usage_observer.get()) is not None:
                observer(cache_usage(body))
            return message
        except ModelGatewayError:
            raise
        except (TimeoutError, httpx.TimeoutException) as exc:
            raise ModelGatewayError('模型响应超时，请稍后重试。', 504) from exc
        except (httpx.HTTPError, KeyError, ValueError, IndexError, TypeError) as exc:
            raise ModelGatewayError('无法读取模型响应，请检查 API 地址及兼容性。', 502) from exc

    async def probe(self) -> dict[str, Any]:
        try:
            async with httpx.AsyncClient(timeout=5, follow_redirects=False) as client:
                response = await client.get(self.base_url + '/models', headers=self.headers)
            if response.status_code in (401, 403):
                return {'state': 'unauthorized'}
            if response.status_code in (404, 405):
                return {'state': 'unverified'}
            if response.status_code == 429:
                return {'state': 'limited'}
            if response.status_code != 200:
                return {'state': 'disconnected'}
            data = response.json()
            models = data.get('data') if isinstance(data, dict) else None
            if not isinstance(models, list) or any(
                not isinstance(model, dict) or not isinstance(model.get('id'), str) for model in models
            ):
                return {'state': 'unverified'}
            if not any(model['id'] == self.model for model in models):
                return {'state': 'model_unlisted'}
            return {'state': 'connected', 'verified_by': 'models'}
        except httpx.HTTPError:
            return {'state': 'disconnected'}
        except (ValueError, TypeError):
            return {'state': 'unverified'}
