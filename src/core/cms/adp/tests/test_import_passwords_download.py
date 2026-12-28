"""Одноразовая выдача. Вместо таблицы возвращаем тестовые байты."""

import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier
from types import SimpleNamespace
from unittest.mock import patch

from django.conf import settings
from django.test import SimpleTestCase

from src.core.cms.adp.services import import_users_passwords as passwords
from src.core.cms.adp.views_import import ImportUsersPasswordsDownloadView


class ImportPasswordsDownloadTests(SimpleTestCase):
    task_id = 'abc12345'
    user = SimpleNamespace(is_authenticated=True, id=7)

    def setUp(self):
        cache = Path(settings.VIRTUAL_ENV_DIR) / 'cache'
        directory = self.enterContext(TemporaryDirectory(dir=cache))
        self.enterContext(patch.object(passwords, '_storage_dir', return_value=Path(directory)))
        self.build = self.enterContext(patch.object(passwords, 'build_passwords_excel', return_value=b'ready'))
        self.payload = {'initiated_by_user_id': self.user.id, 'entries': [{'username': 'demo'}]}
        self.legacy = passwords._legacy_payload_path(self.task_id)
        self.legacy.write_text(json.dumps(self.payload), encoding='utf-8')

    def download(self, user=None):
        request = SimpleNamespace(user=user or self.user)
        return ImportUsersPasswordsDownloadView().get(request, self.task_id)

    def test_build_failure_allows_retry_and_success_consumes_both_formats(self):
        encrypted = passwords._payload_path(self.task_id)
        encrypted.write_bytes(b'protected')
        self.enterContext(patch.object(passwords, 'decrypt_bytes', return_value=json.dumps(self.payload).encode()))
        self.build.side_effect = [ValueError('writer failed'), b'ready']
        with self.assertRaises(ValueError):
            self.download()
        self.assertTrue(encrypted.exists())
        self.assertTrue(passwords.is_passwords_download_available(self.task_id, self.user))
        response = self.download()
        self.assertEqual(response.content, b'ready')
        self.assertIn('no-store', response['Cache-Control'])
        self.assertFalse(encrypted.exists())
        self.assertFalse(self.legacy.exists())
        self.assertEqual(self.download().status_code, 410)

    def test_transient_read_failure_keeps_payload(self):
        with patch.object(Path, 'open', side_effect=OSError('read failed')):
            with self.assertRaises(OSError):
                self.download()
        self.assertTrue(self.legacy.exists())
        self.assertEqual(self.download().status_code, 200)

    def test_forbidden_request_keeps_payload(self):
        with patch.object(passwords.PermissionService, 'can_manage_users_as_global_admin', return_value=False):
            response = self.download(SimpleNamespace(is_authenticated=True, id=8))
        self.assertEqual(response.status_code, 403)
        self.build.assert_not_called()
        self.assertEqual(self.download().status_code, 200)

    def test_concurrent_requests_have_only_one_winner(self):
        both_read = Barrier(2, timeout=5)

        def build(entries):
            both_read.wait()
            return b'ready'

        self.build.side_effect = build
        with ThreadPoolExecutor(max_workers=2) as pool:
            jobs = [pool.submit(self.download) for _ in range(2)]
            self.assertCountEqual([job.result().status_code for job in jobs], [200, 410])
        self.assertFalse(passwords.is_passwords_download_available(self.task_id, self.user))
