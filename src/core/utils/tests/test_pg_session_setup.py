from types import SimpleNamespace
from unittest.mock import MagicMock, call, patch

from django.test import SimpleTestCase

from src.core.system import runtime_warmup
from src.core.utils.database import module_schema, schema_runtime


class PostgreSQLSessionTests(SimpleTestCase):
    def setUp(self):
        self.cursor = MagicMock()
        self.db = SimpleNamespace(
            vendor='postgresql', alias='default', settings_dict={'NAME': 'example'}, cursor=MagicMock()
        )
        self.db.cursor.return_value.__enter__.return_value = self.cursor
        self.enterContext(patch.object(module_schema, 'installed_module_schema_names', return_value=['m_demo']))
        self.enterContext(patch.object(module_schema, 'search_path_for_process', return_value='m_demo,core'))

    def test_existing_schemas_and_process_path_need_one_command(self):
        self.cursor.fetchone.return_value = ('m_demo,core', ['core', 'm_demo'])
        schema_runtime._on_connection_created(None, self.db)
        self.cursor.execute.assert_called_once()
        sql, params = self.cursor.execute.call_args.args
        self.assertIn('pg_catalog.set_config', sql)
        self.assertIn('pg_catalog.pg_namespace', sql)
        self.assertEqual(params, ['m_demo,core', ['core', 'm_demo']])

    def test_missing_schema_is_created_and_reconnect_resets_path(self):
        self.cursor.fetchone.return_value = ('m_demo,core', ['core'])
        schema_runtime._on_connection_created(None, self.db)
        self.cursor.execute.assert_called_with('CREATE SCHEMA IF NOT EXISTS m_demo')
        self.assertEqual(self.cursor.execute.call_count, 2)
        self.cursor.reset_mock()
        schema_runtime._on_connection_created(None, self.db)
        self.cursor.execute.assert_called_once_with('SET search_path TO m_demo,core')

    def test_schema_check_outside_connection_hook_preserves_migration_path(self):
        self.cursor.fetchall.return_value = [('core',), ('m_demo',)]
        schema_runtime.ensure_pg_schemas(self.db)
        self.cursor.execute.assert_called_once()
        self.assertNotIn('search_path', self.cursor.execute.call_args.args[0])

    def test_maintenance_and_sqlite_are_untouched(self):
        self.db.settings_dict['NAME'] = 'postgres'
        schema_runtime._on_connection_created(None, self.db)
        self.db.settings_dict['NAME'] = 'example'
        self.db.vendor = 'sqlite'
        schema_runtime._on_connection_created(None, self.db)
        self.db.cursor.assert_not_called()


class AsgiPoolTests(SimpleTestCase):
    def setUp(self):
        self.settings = {'CONN_MAX_AGE': 0, 'OPTIONS': {'connect_timeout': 3}}
        self.db = SimpleNamespace(
            vendor='postgresql', settings_dict=self.settings, close=MagicMock(), timezone_name='UTC'
        )
        self.enterContext(patch.object(runtime_warmup, 'connections', {'default': self.db}))
        self.size = self.enterContext(patch.object(runtime_warmup.env, 'int', return_value=6))

    def test_pool_is_opt_in_and_respects_persistent_connections(self):
        self.size.return_value = 0
        runtime_warmup.configure_asgi_pool()
        self.size.return_value = 6
        for age in (60, None):
            self.settings['CONN_MAX_AGE'] = age
            runtime_warmup.configure_asgi_pool()
        self.db.close.assert_not_called()
        self.assertNotIn('pool', self.settings['OPTIONS'])

    def test_custom_connection_settings_are_untouched(self):
        for options in ({'pool': True}, {'assume_role': 'reader'}, {'prepare_threshold': 0}):
            self.settings['OPTIONS'] = options
            runtime_warmup.configure_asgi_pool()
            self.assertIs(self.settings['OPTIONS'], options)
        self.db.close.assert_not_called()

    def test_pool_reuses_only_reset_sessions(self):
        runtime_warmup.configure_asgi_pool()
        runtime_warmup.configure_asgi_pool()
        self.db.close.assert_called_once_with()
        self.assertTrue(self.settings['CONN_HEALTH_CHECKS'])
        self.assertEqual(self.settings['OPTIONS']['connect_timeout'], 3)
        pool = self.settings['OPTIONS']['pool']
        self.assertEqual((pool['min_size'], pool['max_size']), (0, 6))
        raw = MagicMock()
        raw.info.parameter_status.return_value = 'Europe/London'
        pool['reset'](raw)
        self.assertIs(raw.autocommit, True)
        self.assertEqual(raw.execute.call_args_list, [
            call('DISCARD ALL'),
            call("SELECT set_config('TimeZone', %s, false)", ('UTC',)),
        ])
        raw.execute.reset_mock()
        raw.info.parameter_status.return_value = 'UTC'
        pool['reset'](raw)
        raw.execute.assert_called_once_with('DISCARD ALL')
