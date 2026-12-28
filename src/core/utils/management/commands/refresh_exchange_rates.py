from django.core.management.base import BaseCommand, CommandError
from django.utils.translation import gettext as _

from src.core.utils.exchange_rates import refresh_monthly_rates


class Command(BaseCommand):
    help = _('Обновить месячные курсы валют по ежедневным котировкам Банка России.')

    def add_arguments(self, parser):
        parser.add_argument('--force', action='store_true', help=_('Заново загрузить историю с 2002 года.'))

    def handle(self, *args, **options):
        try:
            result = refresh_monthly_rates(force=options['force'])
        except (ValueError, OSError) as exc:
            raise CommandError(str(exc)) from exc
        self.stdout.write(str(result) if result else _('Курсы сегодня уже обновлялись.'))
