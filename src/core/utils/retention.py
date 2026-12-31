from collections.abc import Callable
from dataclasses import dataclass
from datetime import timedelta
from logging import Logger

from django.conf import settings
from django.db.models import QuerySet
from django.utils import timezone


@dataclass(frozen=True)
class RetentionPolicy:
    setting: str
    time_field: str
    batch_size: int
    unit: str
    logger: Logger
    label: str

    def days(self, override: int | None) -> int:
        return override if override is not None else getattr(settings, self.setting, 0)

    def purge(
        self,
        queryset: QuerySet,
        *,
        retention_days: int | None,
        batch_size: int,
        dry_run: bool,
        remove_one: Callable | None = None,
    ) -> int:
        days = self.days(retention_days)
        if days <= 0:
            self.logger.info('%s: retention отключён (%s=%s)', self.label, self.setting, days)
            return 0

        cutoff = timezone.now() - timedelta(days=days)
        expired = queryset.filter(**{f'{self.time_field}__lt': cutoff})
        if dry_run:
            count = expired.count()
            self.logger.info('%s dry-run: %s %s старше %s дней (до %s)',
                             self.label, count, self.unit, days, cutoff.isoformat())
            return count

        total = 0
        size = max(1, batch_size)
        records = expired.order_by('pk')
        if remove_one is None:
            records = records.values_list('pk', flat=True)

        remaining = records
        while batch := list(remaining[:size]):
            # Курсор запоминаем до удаления. Неуспешную запись повторим только в следующем запуске.
            last_pk = batch[-1].pk if remove_one is not None else batch[-1]
            remaining = records.filter(pk__gt=last_pk)
            if remove_one is None:
                deleted, _ = expired.filter(pk__in=batch).delete()
                total += deleted
                continue
            for record in batch:
                try:
                    remove_one(record)
                    total += 1
                except Exception:
                    self.logger.exception('%s: ошибка обработки id=%s', self.label, record.pk)

        if total:
            self.logger.info('%s: удалено %s %s старше %s дней', self.label, total, self.unit, days)
        return total
