from collections.abc import Callable

from django.core.management.base import BaseCommand

from src.core.utils.retention import RetentionPolicy


class RetentionCommand(BaseCommand):
    policy: RetentionPolicy
    purge: Callable[..., int]

    def add_arguments(self, parser):
        parser.add_argument(
            '--days', type=int,
            help=f'Срок хранения в днях (переопределяет {self.policy.setting})',
        )
        parser.add_argument(
            '--batch-size', type=int, default=self.policy.batch_size,
            help=f'Размер пакета удаления (по умолчанию {self.policy.batch_size})',
        )
        parser.add_argument('--dry-run', action='store_true', help='Подсчитать записи без удаления')

    def handle(self, *args, **options):
        days = self.policy.days(options['days'])
        dry_run = options['dry_run']
        if days <= 0 and not dry_run:
            self.stderr.write(self.style.WARNING(
                f'{self.policy.setting}=0 — укажите --days или задайте переменную в .env'
            ))
            return

        count = self.purge(retention_days=days, batch_size=options['batch_size'], dry_run=dry_run)
        if dry_run:
            self.stdout.write(f'Будет удалено {self.policy.unit}: {count}')
        else:
            self.stdout.write(self.style.SUCCESS(f'Удалено {self.policy.unit}: {count}'))
