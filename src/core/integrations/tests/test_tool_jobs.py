"""Isolated job state machine and authorization, with no broker or persistent test database."""

from datetime import timedelta
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch
from uuid import uuid4

from django.core.exceptions import PermissionDenied
from django.db import connections
from django.db.backends.sqlite3.base import DatabaseWrapper
from django.utils import timezone

from core.shared.tools import ToolError
from src.core.integrations.models import ToolJob
from src.core.tools import jobs


class JobTests(TestCase):
    def setUp(self):
        old = connections['default']
        temp = DatabaseWrapper(dict(old.settings_dict, ENGINE='django.db.backends.sqlite3', NAME=':memory:',
                                    USER='', PASSWORD='', HOST='', PORT='', OPTIONS={}, TIME_ZONE=None),
                               alias='default')
        self.addCleanup(connections.__setitem__, 'default', old)
        self.addCleanup(temp.close)
        connections['default'] = temp
        with temp.schema_editor() as editor:
            editor.create_model(ToolJob)

        self.user = SimpleNamespace(is_authenticated=True, public_id=uuid4(), is_active=True)
        self.args = dict(module='demo', operation='media.probe', user=self.user, source=uuid4(), request_id=uuid4())
        self.resolve = Mock(return_value=('demo/assets/video.mp4', 'v1'))
        self.enterContext(patch.object(jobs.bridge, 'all', return_value={'demo': ['media.probe']}))
        self.enterContext(patch.object(jobs.bridge, 'call', self.resolve))
        users = self.enterContext(patch.object(jobs, 'get_user_model')).return_value.objects
        users.get.return_value = self.user
        self.enqueue = self.enterContext(patch.object(jobs.execute, 'apply_async'))
        self.route = self.enterContext(patch.object(jobs, '_route', return_value=('demo', 'worker')))
        self.enterContext(patch.object(jobs, 'node_name', return_value='worker'))
        self.enterContext(patch.object(jobs, 'record'))
        self.enterContext(patch.object(jobs, 'local_operations', return_value=['media.probe']))
        self.enterContext(patch.object(jobs, 'resolve_plan', return_value={
            'tools': [{'consumers': [{'module': 'demo', 'operations': ['media.probe'], 'queues': ['demo']}]}]
        }))

    def test_denies_undeclared_source_or_local_path(self):
        for bad in (None, ('/etc/file', '1'), ('other/file', '1'), ('demo/../other', '1')):
            self.resolve.return_value = bad
            with self.assertRaises(PermissionDenied):
                jobs.submit(**self.args)
        self.enqueue.assert_not_called()

    def test_idempotent_submission_and_one_delivery(self):
        first = jobs.submit(**self.args)
        self.assertEqual(first, jobs.submit(**self.args))
        self.enqueue.assert_called_once()
        with self.assertRaises(ToolError):
            jobs.submit(**dict(self.args, source=uuid4()))
        with patch.object(jobs, '_process', return_value=({'duration': 1}, None)) as process:
            jobs.execute(first['id'])
            jobs.execute(first['id'])
            process.assert_called_once()
        result = jobs.status(module='demo', user=self.user, job_id=first['id'])
        self.assertEqual(result['state'], 'success')
        self.assertEqual(result['result'], {'duration': 1})

    def test_expiry_and_cancellation_reject_late_result(self):
        first = jobs.submit(**self.args)
        params = dict(module='demo', user=self.user, job_id=first['id'])
        stranger = SimpleNamespace(is_authenticated=True, public_id=uuid4())
        for fn in (jobs.status, jobs.cancel):
            with self.assertRaises(PermissionDenied):
                fn(**dict(params, user=stranger))
        def cancel(*args):
            jobs.cancel(**params)
            return {'duration': 1}, None
        with patch.object(jobs, '_process', side_effect=cancel):
            jobs.execute(first['id'])
        self.assertEqual(jobs.status(**params)['state'], 'cancelled')
        self.assertEqual(jobs.status(**params)['result'], {})
        job = jobs.submit(**dict(self.args, request_id=uuid4()))
        ToolJob.objects.filter(id=job['id']).update(deadline=timezone.now() - timedelta(seconds=1))
        self.assertEqual(jobs.status(**dict(params, job_id=job['id']))['reason'], 'executor_lost')

    def test_no_executor_and_broker_failure(self):
        self.route.side_effect = ToolError('no_executor', 'unavailable')
        with self.assertRaises(ToolError):
            jobs.submit(**self.args)
        self.enqueue.assert_not_called()
        self.route.side_effect = None
        self.enqueue.side_effect = RuntimeError('unavailable')
        self.assertEqual(jobs.submit(**self.args)['reason'], 'no_executor')

    def test_worker_must_recheck_permission_and_node(self):
        id_ = jobs.submit(**self.args)['id']
        with patch.object(jobs, 'node_name', return_value='different'):
            jobs.execute(id_)
        self.assertEqual(ToolJob.objects.get(pk=id_).reason, 'no_executor')
        self.resolve.return_value = None
        with self.assertRaises(PermissionDenied):
            jobs.status(module='demo', job_id=id_, user=self.user)

    def test_worker_detects_lost_capability_before_localization(self):
        id_ = jobs.submit(**self.args)['id']
        with patch.object(jobs, 'local_operations', return_value=()), patch.object(jobs, 'get_media_client') as media:
            jobs.execute(id_)
        media.assert_not_called()
        self.assertEqual(ToolJob.objects.get(pk=id_).reason, 'tool_missing')

    def test_real_media_probe_returns_only_metadata_and_releases_cache(self):
        import subprocess
        from core.shared.tools import video, events

        ffmpeg, probe = video.binary_paths()
        if not (ffmpeg.is_file() and probe.is_file()):
            self.skipTest('Нет поставки FFmpeg')
        with jobs.get_scratch_store().session('toolcheck') as work:
            clip = work / 'clip.mp4'
            subprocess.run([str(ffmpeg), '-nostdin', '-loglevel', 'error', '-f', 'lavfi',
                            '-i', 'color=black:s=64x48:r=10:d=1', '-an', '-c:v', 'mpeg4', str(clip)],
                           check=True, timeout=15)
            media = Mock()
            media.size.return_value = clip.stat().st_size
            local = media.localize.return_value
            local.path = str(clip)
            local.cached = True
            id_ = jobs.submit(**self.args)['id']
            with patch.object(jobs, 'get_media_client', return_value=media), patch.object(events, 'record'):
                jobs.execute(id_)
            local.release.assert_called_once()
            result = jobs.status(module='demo', job_id=id_, user=self.user)
            self.assertEqual(result['state'], 'success')
            self.assertEqual(result['result']['streams'][0]['width'], 64)
            self.assertNotIn(str(clip), str(result))
