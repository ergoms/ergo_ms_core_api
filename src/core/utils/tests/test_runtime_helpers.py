import ast
import os
import sys
from pathlib import Path
from unittest.mock import Mock, patch

from django.test import SimpleTestCase

from src.core.utils.celery.manager import CeleryModuleManager
from src.core.utils.celery.module_queues import _worker_spec
from src.core.utils.celery_beat.manager import CeleryBeatModuleManager
from src.core.utils.config_values import literal_string, positive_int
from src.core.utils.os_abstraction.implementations import LinuxImpl, WindowsImpl
from src.core.utils.process_scan import is_celery_process

SCRIPTS = Path(__file__).resolve().parents[4] / 'scripts'


class ApiStartupTests(SimpleTestCase):
    def setUp(self):
        self.enterContext(patch.object(sys, 'path', [str(SCRIPTS), *sys.path]))
        self.enterContext(patch.dict(os.environ, {'PYTHONPATH': 'previous'}))
        import _api_runtime

        self.runtime = _api_runtime

    def test_api_and_media_paths(self):
        r = self.runtime
        for media in (False, True):
            with self.subTest(media=media), patch.object(sys, 'path', []):
                r.ensure_sys_path(media=media)
                first = sys.path.copy()
                r.ensure_sys_path(media=media)
                self.assertEqual(sys.path, first)
                self.assertEqual(first[:3], list(map(str, (r.DEPLOYMENT_DIR, r.PROJECT_ROOT, r.API_DIR))))
                self.assertEqual(str(r.MEDIA_SRC) in first, media)
                env = r.build_api_env(media=media)
                paths = [r.MEDIA_SRC, r.API_DIR, r.PROJECT_ROOT] if media else [r.PROJECT_ROOT, r.API_DIR]
                self.assertEqual(env['PYTHONPATH'], os.pathsep.join([*map(str, paths), 'previous']))
                self.assertEqual(env['PYTHONUTF8'], '1')
                if media:
                    self.assertEqual(env['PYTHONUNBUFFERED'], '1')
                self.assertEqual(os.environ['PYTHONPATH'], 'previous')

    def test_module_environment_keeps_explicit_bind_port(self):
        import start_module_api

        os.environ.update(MODULE_API_BIND_PORT='8123', EXAMPLE_PORT='8001')
        env = start_module_api._build_env('example')
        self.assertEqual(env['API_PORT'], '8123')
        self.assertEqual(env['ERGO_PROCESS_ROLE'], 'module:example')
        self.assertEqual(env['PROCESS_MODULES'], 'example')


class RuntimeHelperTests(SimpleTestCase):
    def test_constants_only(self):
        self.assertEqual(literal_string(ast.Constant('  label ')), 'label')
        for node in (None, ast.Constant('  '), ast.Constant(1), ast.parse('foo()', mode='eval').body):
            self.assertIsNone(literal_string(node))

    def test_worker_limits(self):
        for value in (None, '', 'bad', 0, -2, float('inf')):
            self.assertIsNone(positive_int(value))
        spec = _worker_spec({
            'name': 'demo', 'hostname': 'demo_worker', 'concurrency': -1, 'max_tasks_per_child': '2', 'max_memory_per_child_mb': '4',
        }, queues_from_name=True)
        self.assertEqual(spec['max_memory_per_child'], 4096)
        self.assertEqual(spec['max_tasks_per_child'], 2)
        self.assertEqual(spec['concurrency'], 1)

    def test_paths_and_processes(self):
        for impl in (WindowsImpl(), LinuxImpl()):
            with self.subTest(impl=impl), patch('src.core.utils.process_scan.get_os_abstraction', return_value=impl):
                for path in (r'bin\celery', '/bin/celery', 'celery'):
                    self.assertEqual(impl.basename_from_path(path), 'celery')
                    self.assertTrue(impl.path_ends_with(path, 'celery'))
                    self.assertTrue(is_celery_process([path, 'beat']))
                self.assertEqual(is_celery_process(['Celery.exe', 'worker']), impl.is_windows())
                self.assertTrue(is_celery_process(['python3', '-m', 'celery']))
                self.assertFalse(is_celery_process(['grep', 'celery']))
                self.assertFalse(is_celery_process(['celery']))

    def test_manager_loggers_use_each_module_once(self):
        for manager_type in (CeleryModuleManager, CeleryBeatModuleManager):
            manager = manager_type.__new__(manager_type)
            config = Mock()
            manager.modules_configs = {'sample': config}
            self.assertEqual(manager.get_module_loggers(), {'sample': config.get_module_loggers.return_value})
            config.get_module_loggers.assert_called_once_with()
