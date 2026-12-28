"""Границы кэширования и повторное получение сеанса после смены роли."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import AccessToken

from src.core.cms import client_routes_cache as routes
from src.core.cms.adp.authentication import _jwt_claims_mode
from src.core.cms.adp.menu import menu_cache
from src.core.cms.adp.middleware.permission_request_cache import (
    PermissionRequestCacheMiddleware,
    clear_request_permission_cache,
    get_request_permission_cache,
)
from src.core.cms.adp.models import Policy, UserDevice
from src.core.cms.adp.services import permissions_snapshot_cache as snapshots
from src.core.cms.adp.services.permissions import PermissionService
from src.core.cms.adp.services.session_devices import revoke_user_device_session
from src.core.integrations.transports import http


class RequestTests(SimpleTestCase):
    def test_only_modules_can_use_claims_in_place_of_orm(self):
        for role, expected in [('api', False), ('', False), ('module:demo', True)]:
            with self.settings(MODULE_AUTH_MODE='jwt_claims', ERGO_PROCESS_ROLE=role):
                self.assertEqual(_jwt_claims_mode(), expected)

    def test_no_permission_leak_to_next_task(self):
        clear_request_permission_cache()
        get_request_permission_cache()['admin'] = True
        self.assertNotIn('admin', get_request_permission_cache())

    @override_settings(MENU_CACHE_TTL=60, PERMISSIONS_SNAPSHOT_CACHE_TTL=60)
    def test_partial_group_does_not_enter_menu_or_permissions_cache(self):
        def request(_):
            http.HttpTransport().all('demo')
            with (
                patch.object(menu_cache, 'cache') as menu,
                patch.object(menu_cache, '_menu_cache_key', return_value='key'),
                patch.object(menu_cache, '_build_user_menu_payload', return_value={}),
                patch.object(snapshots, 'cache') as perms,
                patch.object(snapshots, '_snapshot_key', return_value='key'),
                patch.object(snapshots, '_build_payload', return_value={}),
            ):
                menu.get.return_value = perms.get.return_value = None
                user = SimpleNamespace(pk=42)
                menu_cache.get_user_menu_payload(user)
                snapshots.get_user_permissions_payload(user)
                menu.set.assert_not_called()
                perms.set.assert_not_called()

        with (
            patch.object(http, '_remote_bases_for_group', return_value=['http://one']),
            patch.object(http.HttpTransport, '_remote_all', side_effect=TimeoutError),
            self.assertLogs(http.logger, level='ERROR'),
        ):
            PermissionRequestCacheMiddleware(request)(None)


@override_settings(ERGO_PROCESS_ROLE='api', MODULE_AUTH_MODE='jwt_claims', CACHES={
    'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache', 'LOCATION': 'session-perf'},
})
class SessionTests(TestCase):
    def setUp(self):
        cache.clear()
        self.client = APIClient()
        self.user = get_user_model().objects.create_user(username='session_test', password='Password-456')
        self.keeper = get_user_model().objects.create_superuser(username='keeper_session', password='Password-789')
        self.admin = PermissionService._get_or_create_admin_role()
        self.basic = PermissionService._get_or_create_default_role()
        PermissionService.assign_role_to_user(self.user, self.admin)

    def test_refresh_recalculates_claims_and_checks_revocation(self):
        login = self.client.post(reverse('authorization'), {
            'username': self.user.username, 'password': 'Password-456',
        }, format='json')
        self.assertEqual(login.status_code, 200)
        self.assertTrue(AccessToken(login.data['access'])['is_admin'])
        PermissionService.assign_role_to_user(self.user, self.basic, assigned_by=self.keeper)
        renewed = self.client.post(reverse('token_refresh'), {}, format='json')
        self.assertEqual(renewed.status_code, 200)
        self.assertFalse(AccessToken(renewed.data['access'])['is_admin'])
        bootstrap = renewed.data['session_bootstrap']
        self.assertFalse(bootstrap['permissions']['is_global_admin'])
        self.assertIn('menu_items', bootstrap['menu'])
        revoke_user_device_session(UserDevice.objects.get(user=self.user))
        rejected = self.client.post(reverse('token_refresh'), {}, format='json')
        self.assertIn(rejected.status_code, (400, 401))
        self.assertNotIn('access', rejected.data)

    def test_denials_read_once_per_role_and_request(self):
        first = SimpleNamespace(role=self.basic)
        other = SimpleNamespace(role=self.admin)
        check = PermissionService._api_deny_covers_module

        def request(_):
            check(first, [], 'demo')
            check(first, [], 'other')
            check(other, [], 'demo')

        with patch.object(Policy.objects, 'filter') as query:
            query.return_value.values_list.return_value = ['/api/demo/**']
            for _ in range(2):
                PermissionRequestCacheMiddleware(request)(None)
            self.assertEqual(query.call_count, 4)


class ClientRouteCacheTests(SimpleTestCase):
    def test_exact_files_and_one_read_for_both_maps(self):
        with TemporaryDirectory() as tmp, patch.object(routes, 'ModuleDiscoverer') as discoverer:
            path = Path(tmp) / 'routes.js'
            path.write_text('first', encoding='utf-8')
            files = {'core:demo': str(path)}
            discoverer.return_value.discover_client_route_modules.return_value = files
            payload = dict(fingerprint=routes._get_fingerprint(), data={}, catalog={},
                           by_route_name={'demo': '/demo/'}, module_prefixes={'demo': ['/demo/']})
            with patch.object(routes, 'read_bin_cache', return_value=json.loads(json.dumps(payload))) as read:
                names, prefixes = routes.get_menu_route_maps()
                read.assert_called_once()
                self.assertEqual(names['demo'], prefixes['demo'][0])
            path.write_text('edited version', encoding='utf-8')
            self.assertFalse(routes._is_cache_valid(payload))
            payload['fingerprint'] = routes._get_fingerprint()
            files.clear()
            self.assertFalse(routes._is_cache_valid(payload))
