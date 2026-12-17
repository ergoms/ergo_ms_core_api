"""
Прогрев соединений PostgreSQL и cache (Redis) при старте процесса API.

Вызывать из asgi.py / wsgi.py после get_*_application(), не из AppConfig.ready():
иначе Django выдаёт RuntimeWarning (доступ к БД до полной инициализации apps).

Первый HTTP-запрос после «Listening» у daphne не должен ждать cold connect к БД и кэшу.
"""

from __future__ import annotations

import logging
import time
from functools import partial

from django.db import connections

from src.config.env import env

logger = logging.getLogger(__name__)

WARMUP_CACHE_KEY = '__ergo_runtime_warmup__'
_REDIS_WARMUP_ATTEMPTS = 5
_REDIS_WARMUP_DELAY_SEC = 0.5


def _reset_session(raw, *, timezone):
    # Не передаём следующему запросу настройки, временные таблицы и блокировки.
    raw.autocommit = True
    raw.execute('DISCARD ALL')
    if timezone and raw.info.parameter_status('TimeZone') != timezone:
        raw.execute("SELECT set_config('TimeZone', %s, false)", (timezone,))


def configure_asgi_pool() -> None:
    size = env.int('API_DATABASE_POOL_SIZE', default=0)
    if size <= 0:
        return
    db = connections['default']
    config = db.settings_dict
    if db.vendor != 'postgresql' or config.get('CONN_MAX_AGE', 0) != 0:
        return
    options = config.get('OPTIONS', {})
    if 'pool' in options or options.get('assume_role') or options.get('prepare_threshold') is not None:
        return
    # Соединение, открытое при инициализации приложений, ещё не принадлежит пулу.
    db.close()
    config['CONN_HEALTH_CHECKS'] = True
    config['OPTIONS'] = {
        **options,
        'pool': {
            'min_size': 0,
            'max_size': size,
            'reset': partial(_reset_session, timezone=db.timezone_name),
        },
    }


def warmup_runtime_connections() -> None:
    """Устанавливает соединение с БД и проверяет cache backend; ошибки не прерывают старт."""
    try:
        connection = connections['default']
        try:
            with connection.cursor() as cursor:
                cursor.execute('SELECT 1')
        finally:
            if connection.settings_dict.get('OPTIONS', {}).get('pool'):
                connection.close()
    except Exception as exc:
        logger.warning('[WARNING] Прогрев PostgreSQL не удался: %s', exc)

    try:
        from django.core.cache import cache
        from src.config.redis_runtime import effective_cache_backend

        attempts = _REDIS_WARMUP_ATTEMPTS if effective_cache_backend() == 'redis' else 1
        last_exc: Exception | None = None
        for attempt in range(attempts):
            try:
                cache.set(WARMUP_CACHE_KEY, 1, timeout=1)
                cache.get(WARMUP_CACHE_KEY)
                last_exc = None
                break
            except Exception as exc:
                last_exc = exc
                if attempt + 1 < attempts:
                    time.sleep(_REDIS_WARMUP_DELAY_SEC)
        if last_exc is not None:
            logger.warning('[WARNING] Прогрев cache/Redis не удался: %s', last_exc)
    except Exception as exc:
        logger.warning('[WARNING] Прогрев cache/Redis не удался: %s', exc)
