# -*- coding: utf-8 -*-
"""Удаление записей журнала действий старше заданного срока."""

from src.core.audit.retention import POLICY, purge_old_audit_events
from src.core.utils.management.retention import RetentionCommand


class Command(RetentionCommand):
    help = (
        'Удаляет записи журнала действий старше AUDIT_RETENTION_DAYS '
        '(или --days). При --dry-run только подсчитывает.'
    )

    policy = POLICY
    purge = staticmethod(purge_old_audit_events)
