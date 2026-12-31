from unittest import TestCase
from unittest.mock import patch

from src.core.tools import cluster


class ClusterInventoryTests(TestCase):
    @patch.object(cluster, 'node_name', return_value='core')
    @patch.object(cluster.bridge, 'all')
    @patch.object(cluster, 'host_inventory')
    def test_module_server_supplies_packages_and_worker(self, local, hosts, name):
        local.return_value = dict(
            packages=[dict(name='ffmpeg', modules=[], required=False, status='missing')],
            modules=[], nodes=[dict(name='core')], events=[dict(time='1')],
        )
        hosts.return_value = {
            'core': cluster.host_inventory,
            'remote': dict(
                packages=[dict(name='ffmpeg', modules=['demo'], required=True, status='ready')],
                modules=[dict(name='demo', tools=['ffmpeg'])],
                nodes=[dict(name='remote'), dict(name='worker'), dict(name='core')],
                events=[dict(time='2')],
            ),
        }
        data = cluster.cluster_inventory()
        local.assert_called_once()
        self.assertEqual(data['packages'][0]['status'], 'ready')
        self.assertTrue(data['packages'][0]['required'])
        self.assertEqual(data['modules'], [dict(name='demo', tools=['ffmpeg'])])
        self.assertEqual([x['name'] for x in data['nodes']], ['core', 'remote', 'worker'])
        self.assertEqual([x['time'] for x in data['events']], ['2', '1'])
