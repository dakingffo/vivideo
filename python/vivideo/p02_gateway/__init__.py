"""P02 API 网关包：FastAPI 路由、输入校验、空间归属校验、异常映射与 ZeroMQ 对话转发。"""
from .app import app, create_app

__all__ = ['app', 'create_app']
