"""Collect one inventory per host via the authenticated internal bridge."""

from core.shared.tools.events import node_name
from src.core.integrations import bridge
from src.core.integrations.module_contracts import TOOLS_INVENTORIES


def register_inventory():
    bridge.provide_many(TOOLS_INVENTORIES, node_name(), host_inventory)


def host_inventory():
    # This provider must never fan out to another bridge call.
    from core.shared.tools.inventory import overview
    from src.core.system.tools import _include_database_status

    data = overview()
    _include_database_status(data)
    return data


def cluster_inventory():
    local = host_inventory()
    hosts = bridge.all(TOOLS_INVENTORIES)
    packages = {row['name']: row for row in local['packages']}
    nodes = {row['name']: row for row in local['nodes']}
    modules = {row['name']: set(row['tools']) for row in local['modules']}
    events = list(local['events'])
    for host, data in hosts.items():
        if host == node_name() or not isinstance(data, dict):
            continue
        for node in data.get('nodes', []):
            if node['name'] == host or node['name'] not in nodes:
                nodes[node['name']] = node
        for item in data.get('modules', []):
            modules.setdefault(item['name'], set()).update(item['tools'])
        for item in data.get('packages', []):
            row = packages.get(item['name'])
            if not row:
                continue
            owners = sorted(set(row['modules']).union(item['modules']))
            required = row['required'] or item['required']
            if item['modules'] and (not row['modules'] or
                                    (item['status'] == 'ready' and row['status'] != 'ready')):
                row.update(item)
            row.update(modules=owners, required=required)
        events.extend(data.get('events', []))
    local['modules'] = [dict(name=name, tools=sorted(tools)) for name, tools in sorted(modules.items())]
    local['nodes'] = list(nodes.values())
    local['events'] = sorted(events, key=lambda e: e['time'], reverse=True)[:100]
    return local
