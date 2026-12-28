from types import SimpleNamespace
from unittest.mock import patch

from django.test import SimpleTestCase

from .. import catalog
from ..serializers import NotificationSerializer


class NotificationLabelTests(SimpleTestCase):
    def test_event_labels_share_catalog_without_leaking_into_another_list(self):
        sections = {
            'main': {
                'module_label': 'Система',
                'events': {'login': {'label': 'Вход', 'category_label': 'Доступ'}},
            },
        }
        row = SimpleNamespace(source_module='main', event_key='login')
        with patch.object(catalog, 'get_catalog', side_effect=[sections, {}]) as load:
            serializer = NotificationSerializer()
            self.assertEqual(serializer.get_module_label(row), 'Система')
            self.assertEqual(serializer.get_event_label(row), 'Вход')
            self.assertEqual(serializer.get_category_label(row), 'Доступ')
            load.assert_called_once_with()
            self.assertEqual(NotificationSerializer().get_module_label(row), 'main')
            self.assertEqual(load.call_count, 2)
