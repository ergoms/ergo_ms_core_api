"""Опросы Celery не делят незавершённое чтение с другим запросом."""
import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, call

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.core.source_monitor import inspect_worker_tasks


class InspectionTests(unittest.TestCase):
    def test_active_and_reserved_have_independent_connections(self):
        app = MagicMock()
        contexts = [MagicMock(), MagicMock()]
        app.connection_for_read.side_effect = contexts
        inspector = app.control.inspect.return_value
        inspector.active.return_value = {'worker': [{'name': 'work', 'id': '1'}, None]}
        inspector.reserved.return_value = {'worker': [{'id': '2', 'request': {'name': 'run', 'args': [3]}}]}
        result = inspect_worker_tasks(app, destination=['worker'])
        self.assertEqual(result, [{'name': 'work', 'id': '1'}, {'name': 'run', 'id': '2', 'args': [3]}])
        self.assertEqual(app.control.inspect.call_args_list, [
            call(connection=ctx.__enter__.return_value, destination=['worker'], timeout=1.0)
            for ctx in contexts
        ])
        for ctx in contexts:
            ctx.__exit__.assert_called_once()

    def test_empty_queues_are_distinct_from_no_reply(self):
        app = MagicMock()
        inspector = app.control.inspect.return_value
        inspector.active.return_value = inspector.reserved.return_value = None
        self.assertIsNone(inspect_worker_tasks(app))
        inspector.reserved.return_value = {'worker': []}
        self.assertEqual(inspect_worker_tasks(app), [])
