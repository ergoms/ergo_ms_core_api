"""Проверки выбора подписей для страницы журнала и повторного использования каталога."""

from types import SimpleNamespace
from unittest.mock import patch

from django.test import SimpleTestCase

from . import catalog
from .serializers import AuditEventListSerializer


class AuditCatalogTests(SimpleTestCase):
    def setUp(self):
        self.spec = {'label': 'Вход', 'icon': 'LogIn', 'category_label': 'Доступ'}
        self.sections = {
            'other': {'module_label': 'Другой', 'actions': {'login': {'label': 'Другой вход'}}},
            'main': {'module_label': 'Система', 'actions': {'login': self.spec}},
        }

    def test_prefers_source_and_falls_back_to_first_match(self):
        with patch.object(catalog, 'get_catalog', return_value=self.sections) as load:
            self.assertIs(catalog.get_action_spec('main', 'login'), self.spec)
            self.assertEqual(catalog.find_action_spec('missing', 'login')['label'], 'Другой вход')
            self.assertIsNone(catalog.find_action_spec('main', 'unknown'))
            self.assertIsNone(catalog.get_action_spec('main', ''))
            self.assertEqual(load.call_count, 3)

    def test_labels_use_one_catalog_per_list(self):
        serializer = AuditEventListSerializer()
        event = SimpleNamespace(action='login', source_module='main')
        with patch.object(catalog, 'get_catalog', return_value=self.sections) as load:
            for _ in range(10):
                self.assertEqual(serializer.get_module_label(event), 'Система')
                self.assertEqual(serializer.get_action_label(event), 'Вход')
                self.assertEqual(serializer.get_icon(event), 'LogIn')
                self.assertEqual(serializer.get_category_label(event), 'Доступ')
            load.assert_called_once_with()

    def test_empty_snapshot_does_not_reload_catalog(self):
        with patch.object(catalog, 'get_catalog') as load:
            self.assertIsNone(catalog.get_action_spec('main', 'login', catalog_data={}))
            load.assert_not_called()
