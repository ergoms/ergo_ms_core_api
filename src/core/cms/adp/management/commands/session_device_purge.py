# -*- coding: utf-8 -*-
"""Удаление записей UserDevice старше заданного срока."""

from src.core.cms.adp.services.device_retention import POLICY, purge_old_user_devices
from src.core.utils.management.retention import RetentionCommand


class Command(RetentionCommand):
    help = (
        'Удаляет записи устройств старше API_SESSION_DEVICE_RETENTION_DAYS '
        '(или --days). Перед удалением отзывает сессию. При --dry-run только считает.'
    )

    policy = POLICY
    purge = staticmethod(purge_old_user_devices)
