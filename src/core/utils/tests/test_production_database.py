import os
from pathlib import Path
from unittest.mock import patch

from django.core.exceptions import ImproperlyConfigured
from django.test import SimpleTestCase

from src.core.utils.database.config_manager import DjangoDatabaseConfigLoader
from src.core.utils.database import config_manager_loaders as loaders


@patch.dict(os.environ, ERGO_ENV='production', ERGO_DB='portable_postgres')
class ProductionDatabaseTests(SimpleTestCase):
    def setUp(self):
        self.loader = DjangoDatabaseConfigLoader(Path('.'), Path('resources'))
        self.config = {'default': dict(engine='postgresql', name='db', user='u',
                                       password='', host='localhost', port=5433)}

    def test_failed_probe_is_never_cached_as_sqlite(self):
        with (
            patch.object(loaders, '_DJANGO_DATABASES_LOADED', False),
            patch.object(loaders, '_DJANGO_DATABASES_CACHE', None),
            patch.object(self.loader, '_load_yaml_config', return_value=self.config),
            patch.object(self.loader.connection_tester, 'test_connection', side_effect=[False, True]),
        ):
            with self.assertRaises(ImproperlyConfigured):
                self.loader.load_config()
            self.assertFalse(loaders._DJANGO_DATABASES_LOADED)
            self.assertEqual(self.loader.load_config()['default']['ENGINE'],
                             'django.db.backends.postgresql')

    def test_bad_or_missing_default_is_fatal(self):
        for raw in (None, {}, {'default': {'name': 'incomplete'}}):
            with self.subTest(raw=raw), self.assertRaises(ImproperlyConfigured):
                self.loader._process_config(raw)

    def test_deferred_connection_keeps_postgres(self):
        self.loader.test_connections = False
        self.assertEqual(self.loader._process_config(self.config)['default']['ENGINE'],
                         'django.db.backends.postgresql')

    def test_explicit_sqlite_and_development_still_supported(self):
        for override in ({'ERGO_DB': 'sqlite'}, {'ERGO_ENV': 'development'}):
            with patch.dict(os.environ, **override):
                self.assertEqual(self.loader._process_config(None)['default']['ENGINE'],
                                 'django.db.backends.sqlite3')
