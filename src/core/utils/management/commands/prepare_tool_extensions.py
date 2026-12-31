"""Подготовка расширений на подключении текущего выпуска перед migrate."""

from django.core.management.base import BaseCommand, CommandError
from django.db import connection, DatabaseError

from src.core.utils.database.module_schema import CORE_SCHEMA, project_root


class Command(BaseCommand):
    help = 'Проверить расширения текущего PostgreSQL перед миграциями'
    requires_system_checks = []

    def add_arguments(self, parser):
        parser.add_argument('--external', action='store_true')

    def handle(self, *args, **options):
        if connection.vendor != 'postgresql':
            return
        from core.shared.tools.inventory import resolve_plan
        from packages.installer import install_package
        from runtime_requirements.phase import installing
        from ergo_modes import ergo_db
        from env_file_loader import load_project_env
        from src.core.utils.database.pg_trgm import ensure_pg_trgm_extension

        root = project_root()
        portable = not options['external'] and ergo_db(load_project_env(root)) == 'portable_postgres'
        for tool in resolve_plan(root)['tools']:
            if tool.get('kind') != 'database' or not tool['required']:
                continue
            vector = tool['name'] == 'pgvector'
            name = 'vector' if vector else 'pg_trgm'
            try:
                if portable and installing():
                    if vector:
                        if install_package(root, 'pgvector'):
                            raise CommandError('Ошибка установки pgvector для portable PostgreSQL')
                    else:
                        ensure_pg_trgm_extension(connection=connection)
                with connection.cursor() as cursor:
                    cursor.execute('SELECT extversion FROM pg_extension e JOIN pg_namespace n '
                                   'ON n.oid=e.extnamespace WHERE e.extname=%s AND n.nspname=%s',
                                   [name, CORE_SCHEMA])
                    row = cursor.fetchone()
                if not row:
                    raise CommandError(f'В текущей БД нужно расширение {name} в схеме {CORE_SCHEMA}. '
                                       'Обратитесь к администратору PostgreSQL перед обновлением.')
                self.stdout.write(f'{name} {row[0]} ({CORE_SCHEMA})')
            except (DatabaseError, RuntimeError) as exc:
                raise CommandError(f'Не удалось проверить расширение {name} в текущей БД') from exc
