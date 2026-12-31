"""Удаление устаревших записей мониторинга клиентов."""

from __future__ import annotations

import logging

from src.core.utils.retention import RetentionPolicy

from .models import ClientMonitorSession

logger = logging.getLogger('celery.core.client_monitor')

POLICY = RetentionPolicy(
    setting='CLIENT_MONITORING_RETENTION_DAYS',
    time_field='last_event_at',
    batch_size=500,
    unit='объектов',
    logger=logger,
    label='client_monitor purge',
)
DEFAULT_BATCH_SIZE = POLICY.batch_size


def purge_old_client_monitor(
    *,
    retention_days: int | None = None,
    batch_size: int = DEFAULT_BATCH_SIZE,
    dry_run: bool = False,
) -> int:
    """Удалить сессии (и cascade events) старше retention_days."""
    return POLICY.purge(
        ClientMonitorSession.objects.all(),
        retention_days=retention_days,
        batch_size=batch_size,
        dry_run=dry_run,
    )
