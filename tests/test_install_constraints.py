"""При установке проверяются все границы версий и активный lock."""
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from packaging.requirements import Requirement

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from commands.install import InstallCommand
from commands import dep_caches


class ConstraintTests(unittest.TestCase):
    def test_compatible_constraints_keep_both_bounds_and_source(self):
        installer = InstallCommand()
        modules = [('a', {'pkg': {'version': '>=1,<2.5', 'source': 'special'}}),
                   ('b', {'pkg': '^2.2'})]
        for order in (modules, modules[::-1]):
            deps, conflicts = installer._merge_dependencies({}, order)
            self.assertFalse(conflicts)
            self.assertEqual(deps['pkg']['source'], 'special')
            spec = Requirement(installer._to_pip_requirement('pkg', deps['pkg'], Path.cwd())).specifier
            self.assertIn('2.3', spec)
            self.assertNotIn('2.1', spec)
            self.assertNotIn('2.5', spec)

    def test_conflict_stops_install_before_any_environment_change(self):
        installer = InstallCommand()
        modules = [('a', {'pkg': '>=1.28,<2'}), ('b', {'pkg': '<1.27'})]
        with patch.object(installer, '_scan_module_configs', return_value=modules), \
                patch.object(installer, '_install_core', return_value=42) as install:
            self.assertEqual(installer.run('--force'), 1)
        install.assert_not_called()

    def test_cleanup_only_touches_top_level_staging_paths_in_project_venv(self):
        base = Path(__file__).resolve().parents[3] / 'virtual_env/cache/tmp'
        with tempfile.TemporaryDirectory(dir=base) as tmp:
            project = Path(tmp)
            site = project / 'virtual_env/python/lib/site-packages'
            outside = project / 'global/site-packages'
            for root in (site, outside):
                (root / '~old').mkdir(parents=True)
                (root / 'valid/~data').mkdir(parents=True)
            with patch.object(dep_caches, '_site_packages_roots', return_value=[site, outside]):
                dep_caches.clean_pip_uninstall_leftovers(project)
            self.assertFalse((site / '~old').exists())
            self.assertTrue((outside / '~old').exists())
            self.assertTrue((site / 'valid/~data').exists())
