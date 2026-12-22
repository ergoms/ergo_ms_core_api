from unittest.mock import patch

from django.test import SimpleTestCase

from src.core.utils.database import module_schema
from src.core.utils.database.module_schema import search_path_for_process


class ModuleProcessSearchPathTests(SimpleTestCase):
    def test_module_process_without_siblings_is_own_then_core(self):
        self.assertEqual(
            search_path_for_process(
                process_role='module:demo_mod',
                colocated_modules=(),
            ),
            'm_demo_mod,core',
        )

    def test_module_process_includes_colocated_sibling_schemas(self):
        path = search_path_for_process(
            process_role='module:demo_mod',
            colocated_modules=('demo_mod', 'other_mod'),
        )
        self.assertEqual(path, 'm_demo_mod,m_other_mod,core')

    def test_process_modules_list_also_gets_colocated_siblings(self):
        path = search_path_for_process(
            process_modules='demo_mod',
            colocated_modules=('other_mod',),
        )
        self.assertEqual(path, 'm_demo_mod,m_other_mod,core')

    def test_module_worker_includes_explicit_dependencies_once(self):
        path = search_path_for_process(
            process_role='module:demo_mod',
            process_modules='demo_mod,dependency',
            colocated_modules=('dependency',),
        )
        self.assertEqual(path, 'm_demo_mod,m_dependency,core')

    def test_core_does_not_resolve_unused_module_neighbors(self):
        with (
            patch.dict('os.environ', {'PROCESS_MODULES': ''}),
            patch.object(module_schema, 'installed_module_schema_names', return_value=['m_demo']),
            patch.object(module_schema, '_colocated_module_dir_names') as neighbors,
        ):
            self.assertEqual(search_path_for_process(process_role='api'), 'core,m_demo')
            neighbors.assert_not_called()
