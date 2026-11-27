"""P09 数据访问包：空间隔离与持久化事务边界。"""
from .errors import ServiceError, StateError
from .paths import SPACES, bundled_tool, checkout_root, data_root, ensure_space_path, media_root, space_root
from .connection import database, require_session, settings_database
from .uow import UnitOfWork

__all__ = [
    'SPACES',
    'ServiceError',
    'StateError',
    'UnitOfWork',
    'bundled_tool',
    'checkout_root',
    'data_root',
    'database',
    'ensure_space_path',
    'media_root',
    'require_session',
    'settings_database',
    'space_root',
]
