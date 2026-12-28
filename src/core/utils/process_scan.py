"""Обход процессов без обрыва на недоступной командной строке."""

from __future__ import annotations

from typing import Iterator

import psutil

from src.core.utils.os_abstraction import get_os_abstraction

# WinError 87 (ReadProcessMemory) psutil не переводит в AccessDenied.
_CMDLINE_ERRORS = (
    psutil.NoSuchProcess,
    psutil.AccessDenied,
    psutil.ZombieProcess,
    OSError,
)


def iter_process_cmdlines() -> Iterator[tuple[psutil.Process, list]]:
    """Пары (процесс, argv). Процесс с недоступной командной строкой пропускается.

    process_iter(attrs=['cmdline']) читает argv внутри итератора, до тела цикла.
    На Windows ReadProcessMemory для части процессов даёт WinError 87, и обход
    обрывается целиком. cmdline() вызываем сами и пропускаем такой процесс.
    """
    for proc in psutil.process_iter():
        try:
            cmdline = proc.cmdline() or []
        except _CMDLINE_ERRORS:
            continue
        yield proc, cmdline


def is_celery_process(cmdline: list) -> bool:
    """Отбирает Python и Celery перед проверкой роли и аргументов процесса."""
    if len(cmdline) < 2:
        return False
    first = str(cmdline[0]).lower()
    return 'python' in first or first.endswith(get_os_abstraction().process_executable_names('celery'))
