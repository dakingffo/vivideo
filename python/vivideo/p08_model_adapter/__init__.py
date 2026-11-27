"""P08 模型适配包：统一外部 LLM API 连接、请求序列化、响应解析与配置管理。"""
from .configs import (
    ModelConfigInput,
    SelectionInput,
    create_config,
    delete_config,
    list_configs,
    select_config,
    selected_config,
    update_config,
)
from .gateway import ModelGateway, ModelGatewayError, cache_usage, usage_observer

__all__ = [
    'ModelConfigInput',
    'ModelGateway',
    'ModelGatewayError',
    'SelectionInput',
    'cache_usage',
    'create_config',
    'delete_config',
    'list_configs',
    'select_config',
    'selected_config',
    'update_config',
    'usage_observer',
]
