"""Request-scoped кэш для PermissionService (один HTTP-запрос — один набор запросов к БД)."""

from __future__ import annotations

import contextvars

from src.core.integrations.transports.http import group_read_scope

_permission_cache: contextvars.ContextVar[dict | None] = contextvars.ContextVar(
    'ergo_permission_cache',
    default=None,
)


def get_request_permission_cache() -> dict:
    cache = _permission_cache.get()
    # Вызов вне middleware (Celery, Redis, команды) не должен сохранять
    # роль пользователя до следующего задания в том же потоке.
    return cache if cache is not None else {}


def clear_request_permission_cache() -> None:
    cache = _permission_cache.get()
    if cache is not None:
        cache.clear()
        cache['denied_api_paths'] = {}


class PermissionRequestCacheMiddleware:
    """Инициализирует пустой кэш прав на время обработки запроса."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        token = _permission_cache.set({'denied_api_paths': {}})
        try:
            with group_read_scope():
                return self.get_response(request)
        finally:
            _permission_cache.reset(token)
