"""Каталог меню модуля: песочница, нормализация, порядок родителей."""

from __future__ import annotations

from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from django.test import SimpleTestCase

from src.core.cms.adp.menu import menu_discovery
from src.core.cms.adp.menu.catalog_apply import _order_behind_siblings, _parent_first
from src.core.cms.adp.menu.catalog_export import normalize_menu_catalog
from src.core.cms.adp.menu.catalog_sandbox import MenuCatalogStore
from src.core.cms.adp.menu.migration_utils import MenuMigrationHelper


class MenuMigrationDiscoveryTests(SimpleTestCase):
    def test_only_applied_migrations_of_the_matching_app_are_replayed(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'demo' / 'api' / 'migrations').mkdir(parents=True)
            entries = [
                ('0001_menu', object(), [], ''),
                ('0002_data_and_menu', object(), [], ''),
            ]
            with (
                patch.object(menu_discovery, 'MODULES_DIR', root),
                patch.object(menu_discovery.apps, 'get_containing_app_config',
                             return_value=SimpleNamespace(label='demo_app')),
                patch.object(menu_discovery, 'load_module_menu_migration_ops', return_value=entries),
                patch('src.core.utils.module_registry.is_module_disabled', return_value=False),
            ):
                discover = menu_discovery.discover_module_menu_migrations
                self.assertEqual(discover(applied_migrations=set()), [])
                result = discover(applied_migrations={
                    ('demo_app', '0001_menu'),
                    ('other_app', '0002_data_and_menu'),
                })
                self.assertEqual(result, [('demo', '0001_menu', entries[0][1])])


class MenuCatalogNormalizeTests(SimpleTestCase):
    def test_rejects_empty(self):
        self.assertIsNone(normalize_menu_catalog({'module': 'demo'}))

    def test_fills_module_source(self):
        catalog = normalize_menu_catalog({
            'module': 'demo',
            'items': [{'name': 'Дом', 'route_name': 'DemoHome'}],
        })
        self.assertEqual(catalog['module_source'], 'modules/demo')
        self.assertEqual(catalog['items'][0]['name'], 'Дом')

    def test_invokes_callable_provider(self):
        catalog = normalize_menu_catalog(lambda: {
            'module': 'demo',
            'module_source': 'modules/demo',
            'items': [{'name': 'Дом', 'route_name': 'DemoHome'}],
        })
        self.assertEqual(catalog['module'], 'demo')


class MenuCatalogSandboxTests(SimpleTestCase):
    def test_helper_replay_exports_tree(self):
        store = MenuCatalogStore()
        helper = MenuMigrationHelper(store.as_apps(), 'modules/demo')
        helper.clear_module_items()
        root = helper.create_group('Демо', 'DemoHome', icon='LayoutGrid')
        helper.create_route('Список', 'DemoList', parent=root, icon='List')
        catalog = store.export('demo', 'modules/demo')
        keys = {item['route_name']: item for item in catalog['items']}
        self.assertEqual(keys['DemoHome']['name'], 'Демо')
        self.assertEqual(keys['DemoList']['parent_catalog_key'], keys['DemoHome']['catalog_key'])
        self.assertEqual(keys['DemoList']['icon'], 'List')


class MenuCatalogParentFirstTests(SimpleTestCase):
    def test_children_follow_parents(self):
        child = {
            'catalog_key': 'modules/demo::route::Child',
            'parent_catalog_key': 'modules/demo::route::Root',
            'name': 'Ребёнок',
        }
        root = {
            'catalog_key': 'modules/demo::route::Root',
            'parent_catalog_key': None,
            'name': 'Корень',
        }
        ordered = _parent_first([child, root])
        self.assertEqual(
            [item['catalog_key'] for item in ordered],
            [root['catalog_key'], child['catalog_key']],
        )


class MenuCatalogNewItemOrderTests(SimpleTestCase):
    def test_new_item_stays_after_custom_sibling_order(self):
        self.assertEqual(_order_behind_siblings(60, [10, 20, 200]), 210)

    def test_new_item_keeps_seed_when_already_last(self):
        self.assertEqual(_order_behind_siblings(60, [10, 20, 50]), 60)
