"""Перенос уже лежащих страниц в таблицу core_parsed_page и удаление файлов.

В базу попадает текст страницы. Архив, PDF и пустой файл туда не пишутся:
пустой удаляется, архив и PDF остаются на диске. Повтор не затирает строку,
которую уже успела записать живая загрузка.

    ergoms api import_parsed_pages --root /path/to/media --prefix <каталог>/pages
    ergoms api import_parsed_pages --root /path/to/media --prefix <каталог>/pages --resume

Чекпоинт — virtual_env/cache/parsed_pages_import/. Журнал команды — stdout,
его забирает служба. Нужны PostgreSQL и каталог на диске. Закрытие чата
службу не останавливает. Пауза — systemctl stop import-parsed-pages,
продолжение — та же команда с --resume.
"""

from __future__ import annotations

import os
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from core.shared.parsed_pages import is_page_body, project_cache_dir, upsert_page

_PROGRESS_EVERY = 200


class Command(BaseCommand):
    help = 'Перенести файлы страниц в сжатую таблицу базы и удалить перенесённые'

    def add_arguments(self, parser):
        parser.add_argument('--root', required=True, help='Корень, внутри которого лежат префиксы')
        parser.add_argument('--prefix', action='append', required=True, help='Относительный каталог. Можно повторить')
        parser.add_argument('--resume', action='store_true', help='Продолжить с чекпоинта')
        parser.add_argument('--keep-files', action='store_true', help='Записать в базу, файлы не удалять')

    def handle(self, *args, **options):
        root = Path(options['root']).expanduser().resolve()
        if not root.is_dir():
            raise CommandError(f'Нет каталога {root}')
        keep = bool(options['keep_files'])
        resume = bool(options['resume'])
        for prefix in options['prefix']:
            self._import_prefix(root, _clean_prefix(prefix), keep=keep, resume=resume)


    def _import_prefix(self, root: Path, prefix: str, *, keep: bool, resume: bool) -> None:
        base = root / prefix
        if not base.is_dir():
            raise CommandError(f'Нет каталога {base}')
        state = project_cache_dir() / 'parsed_pages_import' / prefix.replace('/', '__')
        state.mkdir(parents=True, exist_ok=True)
        manifest = state / 'names.txt'
        cursor_file = state / 'cursor'
        if not resume or not manifest.is_file():
            self.stdout.write(f'{prefix}: составляю список файлов')
            _write_manifest(base, manifest)
            cursor_file.write_text('0', encoding='utf-8')
        start = _read_cursor(cursor_file) if resume else 0
        stored = skipped = empty = 0
        seen = 0
        with manifest.open(encoding='utf-8') as names:
            for line in names:
                rel = line.rstrip('\n')
                if not rel:
                    continue
                seen += 1
                if seen <= start:
                    continue
                path = base / rel
                kind = _take(path, f'{prefix}/{rel}', keep=keep)
                if kind == 'stored':
                    stored += 1
                elif kind == 'empty':
                    empty += 1
                elif kind == 'skipped':
                    skipped += 1
                cursor_file.write_text(str(seen), encoding='utf-8')
                done = stored + skipped + empty
                if done and done % _PROGRESS_EVERY == 0:
                    self.stdout.write(
                        f'{prefix}: просмотрено {seen}, в базе {stored}, '
                        f'оставлено {skipped}, пустых {empty}'
                    )
                    self.stdout.flush()
        self.stdout.write(
            f'{prefix}: готово, просмотрено {seen}, в базе {stored}, '
            f'оставлено {skipped}, пустых {empty}'
        )


def _take(path: Path, stored_path: str, *, keep: bool) -> str:
    if not path.is_file():
        return 'missing'
    size = path.stat().st_size
    if size == 0:
        if not keep:
            path.unlink(missing_ok=True)
        return 'empty'
    with path.open('rb') as source:
        head = source.read(8192)
        if not is_page_body(head):
            return 'skipped'
        body = head if size <= len(head) else head + source.read()
    # Не затирать строку, которую уже положила новая загрузка.
    upsert_page(stored_path, body, overwrite=False)
    if not keep:
        path.unlink(missing_ok=True)
    return 'stored'


def _write_manifest(base: Path, manifest: Path) -> None:
    temporary = manifest.with_suffix('.txt.tmp')
    names: list[str] = []
    for dirpath, dirnames, filenames in os.walk(base):
        dirnames.sort()
        for name in filenames:
            names.append(Path(dirpath, name).relative_to(base).as_posix())
    names.sort()
    temporary.write_text(''.join(f'{name}\n' for name in names), encoding='utf-8')
    temporary.replace(manifest)


def _read_cursor(path: Path) -> int:
    try:
        return max(0, int(path.read_text(encoding='utf-8').strip() or '0'))
    except (OSError, ValueError):
        return 0


def _clean_prefix(value: str) -> str:
    parts = [part for part in value.replace('\\', '/').split('/') if part not in ('', '.')]
    if not parts or any(part == '..' for part in parts):
        raise CommandError(f'Недопустимый префикс {value}')
    return '/'.join(parts)
