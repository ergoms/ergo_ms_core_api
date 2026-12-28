"""
Redis EventBus ModuleBridge (BRIDGE_EVENT_BUS=redis).

Локальные подписчики вызываются синхронно; дополнительно событие
публикуется в Redis для обработчиков на других процессах.
``emit`` возвращает результаты только локальных обработчиков.

В Redis уходит JSON: ``user`` → идентификаторы, пункт меню и
уведомление → плоские dict. Прочий несериализуемый мусор в extra
не публикуется; поля контракта без сериализации дают ошибку.
"""

from __future__ import annotations

import json
import logging
import threading
from datetime import date, datetime
from typing import Any, Callable
from uuid import uuid4

from django.conf import settings

from src.core.integrations.exceptions import BridgePayloadError
from src.core.integrations.module_contracts import (
    ADP_FILTER_GRANTED_ROLE_GROUP_IDS,
    ADP_PERMISSION_CHECK,
    ADP_SESSION_SCOPED_DENIED_PERMISSIONS,
    ADP_SESSION_SCOPED_MODULE_PERMISSIONS,
    MENU_CAN_SEE_ITEM,
    MENU_PREPARE_VISIBILITY,
)

from .local import LocalEventBus
from .payload import jsonable_value, prepare_incoming_kwargs, prepare_outgoing_kwargs
from .user_identity import is_user_like

logger = logging.getLogger('integrations.bridge.redis')

_CHANNEL_PREFIX = 'ergo:bridge:events:'
_listener_lock = threading.Lock()

# Ответ на эти проверки нужен вызывающему коду прямо в emit.
# Обработчики pub/sub не могут добавить свой голос к уже возвращённому результату.
_LOCAL_QUERIES = frozenset({
    ADP_FILTER_GRANTED_ROLE_GROUP_IDS,
    ADP_PERMISSION_CHECK,
    ADP_SESSION_SCOPED_DENIED_PERMISSIONS,
    ADP_SESSION_SCOPED_MODULE_PERMISSIONS,
    MENU_CAN_SEE_ITEM,
    MENU_PREPARE_VISIBILITY,
})


def _jsonable(value: Any) -> Any:
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    return jsonable_value(value)


_CONTRACT_KEYS = frozenset({'item', 'notification', 'user'})


def _event_payload_for_redis(payload: dict[str, Any]) -> dict[str, Any]:
    """Копия payload для pub/sub: user → идентификаторы, item/notification → dict."""
    outgoing = dict(payload)
    prepared = prepare_outgoing_kwargs(outgoing)
    if outgoing.get('user') is not None and not is_user_like(outgoing.get('user')):
        try:
            prepared['user'] = _jsonable(outgoing.get('user'))
        except TypeError:
            prepared.pop('user', None)

    safe: dict[str, Any] = {}
    for key, value in prepared.items():
        try:
            safe[str(key)] = _jsonable(value)
        except TypeError as exc:
            if key in _CONTRACT_KEYS:
                raise BridgePayloadError(
                    f"Bridge Redis: payload {key!r} типа {type(value).__name__} "
                    f"нельзя сериализовать в JSON"
                ) from exc
            logger.warning(
                'Bridge Redis: пропуск payload %s (%s)',
                key,
                type(value).__name__,
            )
    return safe


def _redis_client():
    from src.config.redis_runtime import redis_host, redis_port, redis_url

    try:
        import redis
    except ImportError:
        logger.error('Пакет redis не установлен — RedisEventBus недоступен')
        return None

    db = getattr(settings, 'BRIDGE_REDIS_DB', None)
    if db is None:
        db = 4
    try:
        db = int(db)
    except (TypeError, ValueError):
        db = 4

    url = redis_url(db)
    try:
        return redis.Redis.from_url(url, decode_responses=True)
    except Exception:
        # fallback host/port
        try:
            return redis.Redis(host=redis_host(), port=redis_port(), db=db, decode_responses=True)
        except Exception:
            logger.exception('Не удалось подключить Redis для bridge EventBus')
            return None


class RedisEventBus(LocalEventBus):
    """Local handlers + Redis pub/sub fan-out."""

    _logger = logger

    def __init__(self) -> None:
        super().__init__()
        self._origin = uuid4().hex
        self._listener_started = False
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._pubsub = None

    def subscribe(self, event: str, handler: Callable[..., Any]) -> None:
        if self._subscribe_once(event, handler):
            self._ensure_listener()

    def emit(self, event: str, payload: dict[str, Any]) -> list[Any]:
        results = super().emit(event, payload)
        if event not in _LOCAL_QUERIES:
            self._publish(event, payload)
        return results

    def reset(self) -> None:
        super().reset()
        self._stop_listener()

    def _publish(self, event: str, payload: dict[str, Any]) -> None:
        client = _redis_client()
        if client is None:
            return
        try:
            body = json.dumps(
                {
                    'event': event,
                    'payload': _event_payload_for_redis(payload),
                    'origin': self._origin,
                }
            )
            client.publish(f'{_CHANNEL_PREFIX}{event}', body)
        except BridgePayloadError:
            raise
        except Exception:
            logger.exception("Не удалось опубликовать bridge event '%s'", event)

    def _ensure_listener(self) -> None:
        with _listener_lock:
            if self._listener_started:
                return
            client = _redis_client()
            if client is None:
                return
            self._stop.clear()
            self._thread = threading.Thread(
                target=self._listen_loop,
                name='bridge-redis-eventbus',
                daemon=True,
            )
            self._listener_started = True
            self._thread.start()

    def _stop_listener(self) -> None:
        self._stop.set()
        try:
            if self._pubsub is not None:
                self._pubsub.close()
        except Exception:
            pass
        self._pubsub = None
        self._listener_started = False

    def _listen_loop(self) -> None:
        client = _redis_client()
        if client is None:
            self._listener_started = False
            return
        pubsub = client.pubsub(ignore_subscribe_messages=True)
        self._pubsub = pubsub
        try:
            pubsub.psubscribe(f'{_CHANNEL_PREFIX}*')
            for message in pubsub.listen():
                if self._stop.is_set():
                    break
                if message is None or message.get('type') not in ('pmessage', 'message'):
                    continue
                # Старые отправители дублируют событие в канал с буквальной звёздочкой.
                if message.get('channel') == f'{_CHANNEL_PREFIX}*':
                    continue
                raw = message.get('data')
                if not isinstance(raw, str):
                    continue
                try:
                    data = json.loads(raw)
                except json.JSONDecodeError:
                    continue
                if not isinstance(data, dict):
                    continue
                event = data.get('event')
                payload = data.get('payload') or {}
                origin = data.get('origin')
                if origin == self._origin:
                    # своё же сообщение — локальные handlers уже отработали в emit
                    continue
                if not isinstance(event, str) or event in _LOCAL_QUERIES or not isinstance(payload, dict):
                    continue
                self._dispatch(event, payload, prepare=prepare_incoming_kwargs)
        except Exception:
            logger.exception('Bridge Redis listener stopped with error')
        finally:
            try:
                pubsub.close()
            except Exception:
                pass
            self._listener_started = False
