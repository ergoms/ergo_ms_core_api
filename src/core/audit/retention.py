"""Удаление устаревших записей журнала действий."""

from __future__ import annotations

import logging

from src.core.utils.retention import RetentionPolicy

from .catalog import invalidate_audit_catalog_cache
from .models import AuditEvent

logger = logging.getLogger('core.audit')

POLICY = RetentionPolicy(
    setting='AUDIT_RETENTION_DAYS',
    time_field='created_at',
    batch_size=1000,
    unit='записей',
    logger=logger,
    label='audit purge',
)
DEFAULT_BATCH_SIZE = POLICY.batch_size


def purge_old_audit_events(
    *,
    retention_days: int | None = None,
    batch_size: int = DEFAULT_BATCH_SIZE,
    dry_run: bool = False,
) -> int:
    """Удалить записи старше retention_days. Возвращает число удалённых строк."""
    count = POLICY.purge(
        AuditEvent.objects.all(),
        retention_days=retention_days,
        batch_size=batch_size,
        dry_run=dry_run,
    )
    if count and not dry_run:
        invalidate_audit_catalog_cache()
    return count
