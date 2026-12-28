"""Ответ задачи импорта и смещение в журнале прогресса."""

from types import SimpleNamespace
from unittest.mock import patch

from django.test import SimpleTestCase
from django.utils.translation import gettext as _

from src.core.cms.adp import tasks, views_import


class ImportTaskStatusTests(SimpleTestCase):
    def status(self, task, cursor='0'):
        request = SimpleNamespace(user=SimpleNamespace(id=7), query_params={'last_log_index': cursor})
        with (
            patch('celery.result.AsyncResult', return_value=task),
            patch.object(views_import, 'is_passwords_download_available', return_value=False),
        ):
            return views_import.ImportUsersTaskStatusView().get(request, 'abc12345').data

    def test_completed_task_with_missing_columns_is_an_import_error(self):
        result = tasks.import_users_task.run(b'first_name,last_name\nA,B\n', 'demo.csv', initiated_by_user_id=7)
        data = self.status(SimpleNamespace(state='SUCCESS', result=result))
        self.assertEqual(data['state'], 'SUCCESS')
        self.assertEqual(data['status'], _('Ошибка'))
        self.assertFalse(data['result']['success'])
        self.assertIn('логин', data['result']['error'])

    def test_progress_cursor_is_absolute_even_after_truncation(self):
        logs = [{'level': 'info', 'message': str(i)} for i in range(tasks.MAX_LOGS_IN_META + 3)]
        meta = tasks._import_meta(1, 2, 0, 0, 50, logs, logs[-1], 7)
        task = SimpleNamespace(state='PROGRESS', info=meta)
        first = self.status(task, 'invalid')
        self.assertEqual(first['logs_total'], len(logs))
        self.assertEqual(first['new_logs'], logs[3:])
        self.assertEqual(self.status(task, str(len(logs) - 1))['new_logs'], logs[-1:])
        self.assertEqual(self.status(task, str(len(logs)))['new_logs'], [])

    def test_skipped_row_appears_once_in_complete_log(self):
        with (
            patch.object(tasks, '_load_existing_usernames', return_value=set()),
            patch.object(tasks.RegistrationService, 'is_email_existence_check_enabled', return_value=False),
            patch.object(tasks, 'normalize_welcome_templates', return_value=('', '')),
            patch.object(tasks.bridge, 'emit'),
            patch.object(tasks.import_users_task, 'update_state') as update,
        ):
            result = tasks.import_users_task.run(
                b'first_name,last_name,username\nA,B,\n', 'demo.csv', initiated_by_user_id=7,
            )
        self.assertTrue(result['success'])
        self.assertEqual(result['skipped'], 1)
        self.assertEqual(result['logs'], update.call_args.kwargs['meta']['logs'])
        self.assertEqual([item['level'] for item in result['logs']], ['info', 'warn', 'success'])
