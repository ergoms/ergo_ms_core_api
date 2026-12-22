import os

from django.db import migrations, models

# Каталог таблицы задаётся только на машине, где он создан. Пусто — обычное место базы.
_TABLESPACE = os.environ.get('PARSED_PAGE_TABLESPACE', '').strip()

_OPTIONS = {
    'db_table': 'core_parsed_page',
    'constraints': [
        models.UniqueConstraint(fields=['path'], name='parsed_page_path'),
    ],
}
if _TABLESPACE:
    _OPTIONS['db_tablespace'] = _TABLESPACE


def set_body_compression(apps, schema_editor):
    connection = schema_editor.connection
    if connection.vendor == 'postgresql' and connection.pg_version >= 140000:
        schema_editor.execute('ALTER TABLE core_parsed_page ALTER COLUMN body SET COMPRESSION pglz')


class Migration(migrations.Migration):
    # На уже установленных базах таблица и её содержимое остаются без изменений.
    replaces = [('utils', '0001_parsed_page')]

    initial = True

    dependencies = []

    operations = [
        migrations.CreateModel(
            name='ParsedPage',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('path', models.TextField()),
                ('body', models.BinaryField()),
            ],
            options=_OPTIONS,
        ),
        migrations.RunPython(set_body_compression, reverse_code=migrations.RunPython.noop),
    ]
