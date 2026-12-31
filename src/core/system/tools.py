from django.db import DatabaseError, connection
from django.utils.translation import gettext as _

from core.shared.tools.events import node_name
from src.core.utils.database.module_schema import CORE_SCHEMA


EXTENSIONS = {'pgvector': 'vector', 'pg_trgm': 'pg_trgm'}


def _check_extensions(packages):
    if connection.vendor != 'postgresql':
        for item in packages:
            item.update(status='unsupported', supported=False, reason=_('Требуется PostgreSQL'))
        return
    try:
        with connection.cursor() as cursor:
            cursor.execute(
                'SELECT e.extname, e.extversion FROM pg_catalog.pg_extension e '
                'JOIN pg_catalog.pg_namespace n ON n.oid = e.extnamespace '
                'WHERE n.nspname = %s AND e.extname IN (%s, %s)',
                [CORE_SCHEMA, *EXTENSIONS.values()],
            )
            versions = dict(cursor.fetchall())
    except DatabaseError:
        for item in packages:
            item.update(status='error', reason=_('Не удалось проверить расширения PostgreSQL'))
        return
    for item in packages:
        extension = EXTENSIONS[item['name']]
        if extension in versions:
            item.update(status='ready', installed=True, actual_version=versions[extension], reason='')
        else:
            item.update(status='missing', reason=_('В схеме %(schema)s нет расширения %(name)s') % {
                'schema': CORE_SCHEMA, 'name': extension,
            })


def _include_database_status(data):
    extensions = [item for item in data['packages'] if item['name'] in EXTENSIONS]
    if not extensions:
        return
    _check_extensions(extensions)
    local = next((node for node in data['nodes'] if node['name'] == node_name()), None)
    if local is None:
        return
    for item in extensions:
        if item['status'] == 'ready':
            local['operations'].extend(item['operations'])
        elif item['required']:
            if local['status'] == 'ready':
                local['status'] = item['status']
            local['reason'] = ', '.join(filter(None, (local['reason'], item['name'])))
