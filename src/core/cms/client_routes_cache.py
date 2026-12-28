"""
Кэш индекса client-маршрутов (path → module).

Снижает нагрузку на GetCMSPages и sync_cms_pages: discovery выполняется
только при изменении routes.js в core/ или modules/.
"""

import logging
from pathlib import Path

from src.config.paths import CACHE_DIR
from src.config.settings.base import SYSTEM_DIR
from src.core.cms.scripts import (
    build_module_url_prefixes,
    build_route_name_to_path_index,
    discover_client_routes_catalog,
)
from src.core.utils.auto_api.auto_config import ModuleDiscoverer
from src.core.utils.cache_io import read_bin_cache, write_bin_cache

logger = logging.getLogger('utils')

CACHE_FILE = CACHE_DIR / 'client_routes_index.bin'


def _source_version(path: Path) -> list:
    try:
        stat = path.stat()
        return [str(path), stat.st_mtime_ns, stat.st_size]
    except OSError:
        return [str(path), None, None]


def _get_fingerprint() -> dict:
    # Тот же набор файлов, который читает discover_client_routes_catalog.
    # Сравнение каждого пути замечает и замену модуля, и правки более старого файла.
    routes = ModuleDiscoverer().discover_client_route_modules()
    return {
        'config': _source_version(SYSTEM_DIR / 'core' / 'client' / 'src' / 'config' / 'routes.js'),
        'parser': _source_version(Path(__file__).with_name('scripts.py')),
        'routes': {name: _source_version(Path(path)) for name, path in routes.items()},
    }


def _is_cache_valid(cached: dict) -> bool:
    if not isinstance(cached, dict):
        return False
    if cached.get('fingerprint') != _get_fingerprint():
        return False
    data = cached.get('data')
    catalog = cached.get('catalog')
    by_name = cached.get('by_route_name')
    prefixes = cached.get('module_prefixes')
    return (
        isinstance(data, dict)
        and isinstance(catalog, dict)
        and isinstance(by_name, dict)
        and isinstance(prefixes, dict)
    )


def _build_cache_payload() -> dict:
    catalog = discover_client_routes_catalog()
    data = {
        path: entry.get('module_name', 'core')
        for path, entry in catalog.items()
    }
    return {
        'fingerprint': _get_fingerprint(),
        'data': data,
        'catalog': catalog,
        'by_route_name': build_route_name_to_path_index(catalog),
        'module_prefixes': build_module_url_prefixes(catalog),
    }


def _load_payload(use_cache: bool) -> dict:
    if use_cache:
        cached = read_bin_cache(CACHE_FILE)
        if _is_cache_valid(cached):
            return cached
    payload = _build_cache_payload()
    if use_cache:
        write_bin_cache(CACHE_FILE, payload)
        logger.debug('Кэш client routes обновлён (%s путей)', len(payload['data']))
    return payload


def get_client_routes_index(*, use_cache: bool = True) -> dict[str, str]:
    return dict(_load_payload(use_cache)['data'])


def get_client_routes_catalog(*, use_cache: bool = True) -> dict[str, dict[str, str]]:
    return {path: dict(entry) for path, entry in _load_payload(use_cache)['catalog'].items()}


def get_client_route_name_index(*, use_cache: bool = True) -> dict[str, str]:
    """route_name → path для сопоставления пунктов меню с URL-политиками."""
    return dict(_load_payload(use_cache)['by_route_name'])


def _prefixes(payload: dict) -> dict[str, list[str]]:
    return {name: list(paths) for name, paths in payload['module_prefixes'].items()}


def get_module_url_prefixes(*, use_cache: bool = True) -> dict[str, list[str]]:
    return _prefixes(_load_payload(use_cache))


def get_menu_route_maps() -> tuple[dict[str, str], dict[str, list[str]]]:
    """Обе карты для проверок меню должны относиться к одной версии маршрутов."""
    payload = _load_payload(True)
    return dict(payload['by_route_name']), _prefixes(payload)


def invalidate_client_routes_index_cache() -> None:
    """Удаляет файловый кэш индекса client-маршрутов."""
    try:
        CACHE_FILE.unlink(missing_ok=True)
    except OSError:
        logger.warning('Не удалось удалить %s', CACHE_FILE, exc_info=True)
