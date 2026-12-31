"""Удаление устаревших записей UserDevice."""

from __future__ import annotations

import logging

from src.core.utils.retention import RetentionPolicy

from src.core.cms.adp.models import UserDevice
from src.core.cms.adp.services.session_devices import revoke_user_device_session

logger = logging.getLogger('celery.core.cms.adp')

POLICY = RetentionPolicy(
    setting='API_SESSION_DEVICE_RETENTION_DAYS',
    time_field='last_activity',
    batch_size=200,
    unit='устройств',
    logger=logger,
    label='session device purge',
)
DEFAULT_BATCH_SIZE = POLICY.batch_size


def purge_old_user_devices(
    *,
    retention_days: int | None = None,
    batch_size: int = DEFAULT_BATCH_SIZE,
    dry_run: bool = False,
) -> int:
    """Удалить устройства с last_activity старше retention_days (с revoke сессии)."""
    return POLICY.purge(
        UserDevice.objects.all(),
        retention_days=retention_days,
        batch_size=batch_size,
        dry_run=dry_run,
        remove_one=revoke_user_device_session,
    )
