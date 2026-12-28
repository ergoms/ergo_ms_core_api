"""Общие пути и окружение API ядра, модулей и медиасервера."""

import os
import sys
from pathlib import Path

API_DIR = Path(__file__).resolve().parents[1]
PROJECT_ROOT = API_DIR.parent.parent
MEDIA_SRC = PROJECT_ROOT / 'core' / 'media_api' / 'src'
DEPLOYMENT_DIR = PROJECT_ROOT / 'core' / 'deployment'


def ensure_sys_path(*, media: bool = False) -> None:
    paths = (API_DIR, PROJECT_ROOT, DEPLOYMENT_DIR)
    if media:
        paths = (MEDIA_SRC, *paths)
    for path in paths:
        entry = str(path)
        if entry not in sys.path:
            sys.path.insert(0, entry)


def ensure_api_secret() -> None:
    from security.ensure_secret import ensure_mode_secrets_for_process

    ensure_mode_secrets_for_process(PROJECT_ROOT)


def build_api_env(*, media: bool = False) -> dict[str, str]:
    env = os.environ.copy()
    env['PYTHONIOENCODING'] = 'utf-8'
    env['PYTHONUTF8'] = '1'
    if media:
        env['PYTHONUNBUFFERED'] = '1'
        paths = [str(MEDIA_SRC), str(API_DIR), str(PROJECT_ROOT)]
    else:
        paths = [str(PROJECT_ROOT), str(API_DIR)]
    if env.get('PYTHONPATH'):
        paths.append(env['PYTHONPATH'])
    env['PYTHONPATH'] = os.pathsep.join(paths)
    return env
