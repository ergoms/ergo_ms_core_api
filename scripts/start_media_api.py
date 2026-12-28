"""
Запуск Media API: development — dev/runserver (Daphne, autoreload), production — daphne.

Точка входа для systemd/NSSM и ergoms start-media.
Сценарий совпадает с start_api.py.
"""

import sys

from _api_runtime import PROJECT_ROOT, build_api_env, ensure_api_secret, ensure_sys_path
from _replace_process import replace_current_process


def main() -> int:
    ensure_sys_path(media=True)
    ensure_api_secret()

    from media_server.deploy import (
        build_dev_command,
        build_daphne_command,
        get_media_bind_host,
        get_media_bind_port,
        get_settings_module,
        is_production,
    )
    from src.core.utils.startup_timing import ENV_MEDIA_START_WALL, mark_start

    mark_start(env_key=ENV_MEDIA_START_WALL)

    run_env = build_api_env(media=True)
    run_env.setdefault('DJANGO_SETTINGS_MODULE', get_settings_module())

    host = get_media_bind_host()
    port = get_media_bind_port()

    if is_production():
        cmd = build_daphne_command(sys.executable)
        print(f'Media API (запуск как на сервере): daphne на {host}:{port}')
    else:
        cmd = build_dev_command(sys.executable)
        print(f'Media API (разработка): runserver на {host}:{port}')

    return replace_current_process(cmd, cwd=str(PROJECT_ROOT), env=run_env)


if __name__ == '__main__':
    raise SystemExit(main())
