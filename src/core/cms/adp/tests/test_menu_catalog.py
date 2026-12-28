"""Каталог меню модуля: песочница, нормализация, порядок родителей."""

from __future__ import annotations

from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch

from django.test import SimpleTestCase

from src.core.cms import scripts
from src.core.cms.adp.menu import menu_discovery, user_menu_builder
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


class RouteCatalogTests(SimpleTestCase):
    def test_nested_route_objects_and_arrays_keep_names_and_absolute_paths(self):
        routes = r"""
            export default {
              Dashboard: { path: '/dashboard', children: {
                Inbox: { path: 'inbox', title: 'Папка } [', children: [
                  { path: 'new', name: 'Message', meta: { note: 'ignore \' ] }' } },
                  { path: '/admin', name: 'Admin' },
                ] },
                Team: { path: 'team' },
              } },
            }
        """
        catalog = scripts._extract_routes_catalog_from_js_content(routes, 'demo')
        self.assertEqual(
            {path: item['route_name'] for path, item in catalog.items()},
            {
                '/dashboard': 'Dashboard',
                '/dashboard/inbox': 'Inbox',
                '/dashboard/inbox/new': 'Message',
                '/admin': 'Admin',
                '/dashboard/team': 'Team',
            },
        )

    def test_unclosed_route_container_does_not_publish_partial_catalog(self):
        self.assertEqual(scripts._extract_route_paths_from_js_content("export default {A: {path:'/a'}"), set())
        self.assertIsNone(scripts._find_children_region("children: [ {path: 'x'}"))

    def test_menu_group_uses_route_fields_with_optional_page(self):
        helper = MenuMigrationHelper.__new__(MenuMigrationHelper)
        helper.create_item = Mock()
        parent = object()
        for route_name in (None, 'Inbox'):
            with self.subTest(route_name=route_name):
                helper.create_group('Letters', route_name, parent, 'Mail', False, True, 20)
                helper.create_item.assert_called_once_with(
                    name='Letters', item_type='route', route_name=route_name, parent=parent,
                    icon='Mail', is_active=False, is_admin_only=True, order=20,
                )
                helper.create_item.reset_mock()


class MenuVisibilityTests(SimpleTestCase):
    def test_removed_children_do_not_hide_actions_or_leave_empty_groups(self):
        def item(pk, **extra):
            fields = dict(
                id=pk, public_id=str(pk), catalog_key='', name=str(pk), route_name='',
                icon='', item_type='route', page='', external_url='', order=pk,
            )
            return SimpleNamespace(**(fields | extra))

        tree = {
            1: [
                item(2), item(3, item_type='external', external_url='https://example.invalid'),
                item(4, item_type='offcanvas', page='tools'), item(5, route_name='Page'),
            ],
            2: [item(6, route_name='Restricted')],
            5: [item(7)],
        }
        checker = Mock()
        checker.can_see.side_effect = lambda entry: entry.id != 6
        result = user_menu_builder._build_node(item(1), tree, checker)
        self.assertEqual([row['id'] for row in result['children']], ['3', '4', '5'])
        self.assertEqual(result['children'][-1]['children'], [])
        self.assertEqual(checker.can_see.call_count, 7)
