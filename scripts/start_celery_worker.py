"""
Скрипт запуска Celery worker.

Читает celery_workers.yaml и кэш очередей, при пустом кэше вызывает warmup_celery,
затем запускает celery -A src worker. Django грузится только в Celery-процессе.
"""

import argparse
import json
import os
import signal
import socket
import subprocess
import sys
import time
from typing import Any, Dict, List, Optional

import yaml

from _common import (
    API_DIR,
    PROJECT_ROOT,
    WORKERS_CONFIG,
    ensure_caches,
    exec_celery,
    read_queues_cache,
    setup_celery_script_logging,
)
from celery_balance.subscriptions import QUEUE_SCOPE, queue_target
from src.core.utils.config_values import positive_int
from src.core.utils.process_scan import is_celery_process, iter_process_cmdlines
from src.core.utils.celery.startup_format import format_queues_display

try:
    from celery_balance.cluster import resolve_allowed_queues, resolve_paused_queues
    from celery_balance.overlay import queue_pool_ceiling, worker_override
    from celery_balance.settings import load_settings
except ImportError:  # pragma: no cover — скрипт без пакета deployment
    queue_pool_ceiling = None  # type: ignore[assignment]
    resolve_allowed_queues = None  # type: ignore[assignment]
    resolve_paused_queues = None  # type: ignore[assignment]
    worker_override = None  # type: ignore[assignment]
    load_settings = None  # type: ignore[assignment]


def load_workers_config() -> Dict[str, Any]:
    """Загружает celery_workers.yaml без Django."""
    if not WORKERS_CONFIG.exists():
        return {}
    try:
        with open(WORKERS_CONFIG, 'r', encoding='utf-8') as f:
            return yaml.safe_load(f) or {}
    except Exception:
        return {}


def _cmdline_has_hostname(cmdline: list, hostname: str) -> bool:
    """Совпадение имени целиком: worker@name не должен цеплять worker@name_lag."""
    for index, arg in enumerate(cmdline):
        if arg == f'--hostname={hostname}':
            return True
        if arg in ('--hostname', '-n') and index + 1 < len(cmdline) and cmdline[index + 1] == hostname:
            return True
    return False


def find_celery_worker(queues: Optional[str] = None, hostname: Optional[str] = None) -> bool:
    """Проверяет, запущен ли worker с указанными параметрами."""
    for _proc, cmdline in iter_process_cmdlines():
        if not is_celery_process(cmdline):
            continue
        cmdline_lower = [str(p).lower() for p in cmdline]
        if 'worker' not in cmdline_lower:
            continue
        if hostname and _cmdline_has_hostname(cmdline, hostname):
            return True
        if queues:
            for i, arg in enumerate(cmdline):
                if arg == '-Q' and i + 1 < len(cmdline):
                    worker_queues = set(cmdline[i + 1].lower().split(','))
                    requested = set(q.strip().lower() for q in queues.split(','))
                    if requested.issubset(worker_queues):
                        return True
                    break
        elif not hostname:
            return True
    return False


def resolve_queues(queues_config: Any, all_queues: List[str]) -> Optional[List[str]]:
    """
    Преобразует конфиг очередей в список.
    Возвращает [] для режима 'all' при пустом all_queues (celery без -Q).
    Очереди именованных воркеров модуля общий worker не слушает.
    """
    if queues_config == 'all' or queues_config is None:
        if not all_queues:
            return []
        from src.core.utils.celery.module_queues import (
            dedicated_queue_names,
            supplement_declared_queues,
        )

        names = {'default'}
        names.update(all_queues)
        # Кэш мог быть записан запасным конфигом без отдельных очередей модуля.
        names.update(supplement_declared_queues(names, PROJECT_ROOT / 'modules'))
        names.difference_update(dedicated_queue_names(PROJECT_ROOT / 'modules'))
        return sorted(names)
    if isinstance(queues_config, list):
        return queues_config
    if isinstance(queues_config, str):
        return [q.strip() for q in queues_config.split(',')]
    return []


def build_cmd(
    queues: Optional[List[str]],
    hostname: str,
    loglevel: str = 'info',
    concurrency: Optional[int] = None,
    pool: str = 'threads',
    prefetch_multiplier: Optional[int] = None,
    autoscale_min: Optional[int] = None,
    autoscale_max: Optional[int] = None,
    max_tasks_per_child: Optional[int] = None,
    max_memory_per_child: Optional[int] = None,
) -> List[str]:
    """Формирует команду celery worker. queues=None или [] — без -Q (все очереди)."""
    effective_pool = (pool or 'threads').strip().lower()
    cmd = [
        sys.executable, '-m', 'celery', '-A', 'src', 'worker',
        f'--hostname={hostname}', f'--loglevel={loglevel}',
        f'--pool={effective_pool}', '-E',
    ]
    if queues:
        cmd.extend(['-Q', ','.join(queues)])
    if (
        effective_pool == 'prefork'
        and autoscale_min
        and autoscale_max
        and autoscale_max >= autoscale_min
    ):
        cmd.append(f'--autoscale={autoscale_max},{autoscale_min}')
    elif concurrency:
        cmd.append(f'--concurrency={concurrency}')
    if prefetch_multiplier:
        cmd.append(f'--prefetch-multiplier={prefetch_multiplier}')
    if effective_pool == 'prefork':
        tasks_limit = positive_int(max_tasks_per_child)
        memory_limit = positive_int(max_memory_per_child)
        if tasks_limit:
            cmd.append(f'--max-tasks-per-child={tasks_limit}')
        if memory_limit:
            cmd.append(f'--max-memory-per-child={memory_limit}')
    return cmd


def _is_cluster_agent() -> bool:
    role = os.environ.get('CELERY_CLUSTER_ROLE', '').strip().lower()
    if not role and load_settings is not None:
        role = load_settings(PROJECT_ROOT).cluster_role
    return role == 'agent'


def _start_queues(queues: List[str], *, unrestricted: bool, log) -> List[str]:
    """Ждём первое назначение. Дальше подписки меняет сам Consumer без рестарта."""
    agent = _is_cluster_agent()
    scope = None if agent and unrestricted else set(queues)
    os.environ[QUEUE_SCOPE] = '*' if scope is None else ','.join(queues)
    resolver = resolve_allowed_queues if agent else resolve_paused_queues
    if resolver is None:
        return queues
    next_log = time.monotonic()
    while True:
        try:
            values = resolver(PROJECT_ROOT)
            if values is None or (not agent and not values):
                return queues
            field = 'allowed_queues' if agent else 'pause_queues'
            target = queue_target({field: values}, agent=agent, scope=scope)
            if target:
                return sorted(target) if scope is None else [q for q in queues if q in target]
        except Exception:
            log.debug('Не удалось прочитать план узла', exc_info=True)
        if time.monotonic() >= next_log:
            log.info('Ждём назначения очередей в плане кластера')
            next_log = time.monotonic() + 60
        time.sleep(3 if agent else 15)


def _start_configured_workers(workers: dict, log) -> int:
    """Каждый именованный воркер самостоятельно ждёт выдачи своих очередей."""
    procs = []
    for name, config in workers.items():
        hostname = config.get('hostname', f'worker@{name}')
        if find_celery_worker(hostname=hostname):
            log.info('%s уже запущен, пропуск', hostname)
            continue
        cmd = [sys.executable, os.path.abspath(__file__), '--worker', name]
        procs.append(subprocess.Popen(cmd, cwd=str(API_DIR), start_new_session=True))
        time.sleep(0.3)

    def _on_term(_signum, _frame):
        for proc in procs:
            if proc.poll() is None:
                proc.terminate()

    signal.signal(signal.SIGTERM, _on_term)
    signal.signal(signal.SIGINT, _on_term)
    for proc in procs:
        proc.wait()
    return int(any(proc.returncode for proc in procs))


def _balance_overrides(worker_name: Optional[str]) -> Dict[str, Any]:
    """Overlay auto-режима: concurrency/prefetch/autoscale. Иначе пусто."""
    if load_settings is None or worker_override is None:
        return {}
    try:
        settings = load_settings(PROJECT_ROOT)
        override = worker_override(PROJECT_ROOT, worker_name, mode=settings.mode)
    except Exception:
        return {}
    if override is None:
        return {}
    return {
        'concurrency': override.concurrency,
        'prefetch_multiplier': override.prefetch_multiplier,
        'autoscale_min': override.autoscale_min,
        'autoscale_max': override.autoscale_max,
    }


def _module_pool_size(queues: Optional[List[str]], floor: Optional[int]) -> Optional[int]:
    """Пул threads-воркера модуля по max_parallel его очередей. Сбой — значение из yaml."""
    if queue_pool_ceiling is None:
        return floor
    try:
        return queue_pool_ceiling(PROJECT_ROOT, list(queues or []), floor)
    except Exception:
        return floor


def main() -> int:
    parser = argparse.ArgumentParser(description='Запуск Celery worker')
    parser.add_argument('--worker', type=str, default=None)
    parser.add_argument('--list-workers', action='store_true')
    parser.add_argument('--queues', type=str, default=None)
    parser.add_argument('--hostname', type=str, default=None)
    parser.add_argument('--concurrency', type=int, default=None)
    parser.add_argument('--prefetch-multiplier', type=int, default=None)
    parser.add_argument('--pool', type=str, default=None, help='пул: threads | prefork | solo')
    parser.add_argument('--loglevel', default='info')
    parser.add_argument('--module', default='', help='Очереди и PROCESS_MODULES одного модуля')
    parser.add_argument(
        '--list-module-workers',
        action='store_true',
        help='Напечатать JSON именованных воркеров модуля и выйти',
    )
    parser.add_argument(
        '--verbose',
        action='store_true',
        help='Полные списки очередей и модулей при старте (или ERGO_CELERY_STARTUP_VERBOSE=true)',
    )
    opts = parser.parse_args()

    module_name = (opts.module or '').strip()
    user_queues = bool(opts.queues)
    prefetch_opt = opts.prefetch_multiplier
    module_spec: Optional[Dict[str, Any]] = None

    if opts.list_module_workers:
        from src.core.utils.celery.module_queues import read_module_workers

        specs = read_module_workers(PROJECT_ROOT / 'modules' / module_name) if module_name else []
        sys.stdout.write(json.dumps(specs, ensure_ascii=False))
        return 0

    if opts.verbose:
        os.environ['ERGO_CELERY_STARTUP_VERBOSE'] = 'true'

    # У старых модульных unit-файлов нет User=. Не оставляем воркер и его
    # файлы кэша под root. В контейнерах пользователя определяет образ.
    if module_name and not _is_cluster_agent() and not os.getenv('ERGO_DOCKER_SERVICE_NAME'):
        from lifecycle.host.privilege import drop_to_project_owner

        drop_to_project_owner(PROJECT_ROOT)

    log = setup_celery_script_logging('celery')
    config = load_workers_config()
    workers_config = config.get('workers', {})
    defaults = config.get('defaults', {})
    default_pool = defaults.get('pool', 'threads')
    log.info('Подготовка Celery worker: читаем кэш очередей (warmup_celery при необходимости)...')
    all_queues = ensure_caches(verbose=opts.verbose)
    if module_name:
        from src.core.utils.auto_api.module_load_order import local_module_dependencies

        os.environ['ERGO_PROCESS_ROLE'] = f'module:{module_name}'
        os.environ['PROCESS_MODULES'] = ','.join(local_module_dependencies(module_name))
    else:
        os.environ.setdefault('ERGO_PROCESS_ROLE', 'worker')
    if module_name and opts.worker and not user_queues:
        from src.core.utils.celery.module_queues import find_module_worker, read_module_workers

        module_dir = PROJECT_ROOT / 'modules' / module_name
        module_spec = find_module_worker(module_dir, opts.worker)
        if module_spec is None:
            known = ', '.join(
                spec['name'] for spec in read_module_workers(module_dir)
            ) or 'нет'
            log.error(
                "Воркер '%s' модуля '%s' не найден. Доступные: %s",
                opts.worker,
                module_name,
                known,
            )
            return 1
    elif module_name and not user_queues and not opts.worker:
        from src.core.utils.celery.module_queues import (
            module_worker_queue_names,
            queues_for_module,
        )
        from src.core.utils.celery_config_cache import read_routes_queues_cache

        cached = read_routes_queues_cache(
            validate_fingerprint=False,
            require_worker_fields=False,
        ) or {}
        module_queues = queues_for_module(
            module_name,
            routes=cached.get('routes') or {},
        )
        module_dir = PROJECT_ROOT / 'modules' / module_name
        named = module_worker_queue_names(module_dir)
        module_queues = [name for name in module_queues if name not in named]
        if not module_queues:
            log.info(
                'У модуля %s нет очередей вне именованных воркеров',
                module_name,
            )
            return 0
        opts.queues = ','.join(module_queues)

    if opts.list_workers:
        if not workers_config:
            log.info('В %s нет worker\'ов', WORKERS_CONFIG)
            return 0
        log.info('Worker\'ы:')
        for name, w in workers_config.items():
            q = w.get('queues', [])
            if q == 'all':
                qs = 'все'
            elif isinstance(q, str):
                qs = q
            elif isinstance(q, list):
                qs = ', '.join(q) if q else 'нет'
            else:
                qs = 'нет'
            pool = w.get('pool') or default_pool
            log.info(
                '  %s: %s очереди=%s пул=%s',
                name,
                w.get('description', ''),
                qs,
                pool,
            )
        return 0

    worker_name = opts.worker
    queues_opt = opts.queues
    hostname_opt = opts.hostname
    loglevel_opt = opts.loglevel or defaults.get('loglevel', 'info')
    concurrency_opt = opts.concurrency
    pool_opt = opts.pool or default_pool
    pool = pool_opt
    max_tasks_per_child = None
    max_memory_per_child = None

    if module_spec:
        queues = list(module_spec['queues'])
        hostname = str(module_spec['hostname'])
        concurrency = concurrency_opt or int(module_spec['concurrency'])
        loglevel = loglevel_opt
        pool = module_spec.get('pool') or pool_opt
        max_tasks_per_child = module_spec.get('max_tasks_per_child')
        max_memory_per_child = module_spec.get('max_memory_per_child')
        if prefetch_opt is None:
            prefetch_opt = 1
        worker_name = None
        log.info(
            "Запуск воркера модуля '%s' (%s)",
            module_name,
            module_spec['name'],
        )
        queues_display = format_queues_display(queues, all_queues, verbose=opts.verbose)
        log.info(
            'Режим: именованный воркер модуля, hostname=%s, '
            'очереди=%s, параллелизм=%s, пул=%s',
            hostname,
            queues_display,
            concurrency,
            pool,
        )
    elif worker_name:
        if worker_name not in workers_config:
            log.error(
                "Worker '%s' не найден. Доступные: %s",
                worker_name,
                ', '.join(workers_config.keys()),
            )
            return 1
        w = workers_config[worker_name]
        queues = resolve_queues(w.get('queues'), all_queues)
        hostname = w.get('hostname', f'worker@{worker_name}')
        overlay = {} if concurrency_opt else _balance_overrides(worker_name)
        concurrency = concurrency_opt or overlay.get('concurrency') or w.get('concurrency')
        loglevel = w.get('loglevel') or loglevel_opt
        pool = w.get('pool') or pool_opt
        max_tasks_per_child = w.get('max_tasks_per_child')
        max_memory_per_child = w.get('max_memory_per_child')
        log.info("Запуск worker'а '%s': %s", worker_name, w.get('description', ''))
        queues_display = format_queues_display(queues, all_queues, verbose=opts.verbose)
        log.info(
            'Режим: worker из конфигурации (--worker), hostname=%s, '
            'очереди=%s, параллелизм=%s, пул=%s',
            hostname,
            queues_display,
            concurrency or 'по умолчанию',
            pool,
        )
    elif queues_opt or hostname_opt:
        if queues_opt:
            queue_list = [q.strip() for q in queues_opt.split(',')]
            if all_queues and not module_name:
                invalid = set(queue_list) - set(all_queues) - {'default'}
                if invalid:
                    from src.core.utils.celery.startup_format import format_name_list

                    available = format_name_list(all_queues, verbose=opts.verbose)
                    log.error('Неизвестные очереди: %s. Доступные: %s', invalid, available)
                    return 1
            queues = queue_list
        else:
            queues = resolve_queues(None, all_queues)
        hostname = hostname_opt or (
            f'worker@{module_name}' if module_name else f"worker@{'_'.join(queues or ['all'])[:50]}"
        )
        concurrency = concurrency_opt
        loglevel = loglevel_opt
        pool = pool_opt
        log.info('Запуск Celery worker')
        queues_display = format_queues_display(queues, all_queues, verbose=opts.verbose)
        log.info(
            'Режим: worker из аргументов командной строки, hostname=%s, '
            'очереди=%s, параллелизм=%s, пул=%s',
            hostname,
            queues_display,
            concurrency or 'по умолчанию',
            pool,
        )
    elif workers_config:
        return _start_configured_workers(workers_config, log)
    else:
        queues = resolve_queues(None, all_queues)
        hostname = f"worker@{'_'.join(queues or ['all'])[:50]}"
        concurrency = concurrency_opt
        loglevel = loglevel_opt
        pool = pool_opt
        log.info(
            'Файл celery_workers.yaml не найден. Запуск одного worker\'а со всеми '
            'очередями (без -Q, если кэш пуст).'
        )

    unrestricted = not (module_name or queues_opt) and (
        not worker_name or workers_config[worker_name].get('queues') in (None, 'all')
    )
    if _is_cluster_agent() and unrestricted and not hostname_opt and not worker_name:
        hostname = 'worker@' + (os.environ.get('ERGO_NODE_ID') or socket.gethostname())
    declared = queues
    queues = _start_queues(queues, unrestricted=unrestricted, log=log)
    queues_display = format_queues_display(queues, all_queues, verbose=opts.verbose)
    if find_celery_worker(hostname=hostname):
        log.info('Worker %s уже запущен', hostname)
        return 0

    # Воркер модуля не берёт пул из плана `all`: тот урезан потолком VRAM чужих очередей.
    module_worker = bool(module_spec or module_name)
    overlay = {} if concurrency_opt or module_worker else _balance_overrides(worker_name)
    if overlay.get('concurrency'):
        concurrency = overlay['concurrency']
    if module_worker and prefetch_opt is None:
        prefetch_opt = 1
    if module_worker and not concurrency_opt and str(pool or '').strip().lower() == 'threads':
        concurrency = _module_pool_size(declared, concurrency)
    prefetch = prefetch_opt or overlay.get('prefetch_multiplier')
    log.info(
        'Запуск %s, очереди: %s, пул=%s, параллелизм=%s',
        hostname, queues_display, pool, concurrency or 'по умолчанию',
    )
    cmd = build_cmd(
        queues,
        hostname,
        loglevel,
        concurrency,
        pool=pool,
        prefetch_multiplier=prefetch,
        autoscale_min=overlay.get('autoscale_min'),
        autoscale_max=overlay.get('autoscale_max'),
        max_tasks_per_child=max_tasks_per_child,
        max_memory_per_child=max_memory_per_child,
    )
    return exec_celery(cmd, str(API_DIR))


if __name__ == '__main__':
    sys.exit(main())
