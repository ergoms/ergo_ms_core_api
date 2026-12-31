# -*- coding: utf-8 -*-
"""Удаление записей мониторинга клиентов старше заданного срока."""

from src.core.client_monitor.retention import POLICY, purge_old_client_monitor
from src.core.utils.management.retention import RetentionCommand


class Command(RetentionCommand):
    help = (
        'Удаляет сессии мониторинга клиентов старше CLIENT_MONITORING_RETENTION_DAYS '
        '(или --days). При --dry-run только подсчитывает.'
    )

    policy = POLICY
    purge = staticmethod(purge_old_client_monitor)
