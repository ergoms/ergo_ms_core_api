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


class Migration(migrations.Migration):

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
        # pglz — сжатие крупных значений. Сборка без lz4 остаётся на нём.
        migrations.RunSQL(
            'ALTER TABLE core_parsed_page ALTER COLUMN body SET COMPRESSION pglz',
            reverse_sql=migrations.RunSQL.noop,
        ),
    ]
