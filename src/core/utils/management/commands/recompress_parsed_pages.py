"""Пересжатие страниц с проверкой каждой записи до COMMIT.

Долгий прогон запускается службой ОС через ergoms api recompress_parsed_pages.
Нужны PostgreSQL и доступ к дискам базы. SIGTERM останавливает после порции,
--resume продолжает с последней проверенной порции. Журнал службы — stdout.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import signal
import struct
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from core.shared.page_codec import decode_page, encode_page, is_encoded
from core.shared.parsed_pages import _connection, project_cache_dir

_GIB = 1024**3
_BATCH_BYTES = 48 * 1024**2
_ITEM = struct.Struct('!qI')
_ENTRY = struct.Struct('!q32s32s')
_SELECT = """
    SELECT p.id, p.path, p.xmin::text, p.body, pg_column_size(p.body), sha256(p.body)
    FROM unnest(%s::bigint[]) AS wanted(id)
    CROSS JOIN LATERAL (
        SELECT id, path, xmin, body FROM core_parsed_page
        WHERE id = wanted.id OFFSET 0
    ) AS p
"""
_UPDATE = """
    UPDATE core_parsed_page SET body = %s
    WHERE id = %s AND path = %s AND xmin = %s::xid
"""


def _prepare(row):
    key, path, version, data, size, db_hash = row
    source_hash = hashlib.sha256(data).digest()
    if source_hash != db_hash:
        raise CommandError(f'Страница {key}, SHA-256 исходных данных расходится с PostgreSQL')
    encoded = is_encoded(data)
    raw = decode_page(data) if encoded else data
    packed = None if encoded else encode_page(raw)
    raw_hash = hashlib.sha256(raw).digest() if encoded else source_hash
    digest = _ENTRY.pack(key, hashlib.sha256(path.encode()).digest(), raw_hash)
    return key, path, version, raw, packed, size, digest


def _batch(ids, pool):
    conn = _connection()
    for _ in range(5):
        rows = conn.execute(_SELECT, (ids,), binary=True).fetchall()
        if {row[0] for row in rows} != set(ids):
            raise CommandError('Страница из плана исчезла. Обработка остановлена.')
        prepared = list(pool.map(_prepare, rows))
        del rows
        changes = [(packed, key, path, ver) for key, path, ver, _, packed, _, _ in prepared
                   if packed is not None]
        after = {}
        if changes:
            with conn.transaction() as tx, conn.cursor(binary=True) as cur:
                cur.execute("SET LOCAL lock_timeout = '10s'")
                cur.executemany(_UPDATE, changes)
                if cur.rowcount != len(changes):
                    # Парсер записал новую версию. Повторно читаем всю порцию.
                    tx.force_rollback = True
                    continue
                cur.execute(_SELECT, ([item[1] for item in changes],))
                after = {row[0]: row for row in cur}
                for key, path, _, raw, packed, _, digest in prepared:
                    if packed is None:
                        continue
                    saved = after.get(key)
                    if not saved or saved[1] != path:
                        raise CommandError(f'Страница {key}, после записи не совпал путь или ключ')
                    if saved[3] != packed or hashlib.sha256(packed).digest() != saved[5]:
                        raise CommandError(f'Страница {key}, не совпали сжатые данные или SHA-256 PostgreSQL')
                    restored = decode_page(saved[3])
                    if restored != raw or hashlib.sha256(restored).digest() != digest[-32:]:
                        raise CommandError(f'Страница {key}, не совпали исходные байты или SHA-256')
        return {
            'checked': len(prepared),
            'updated': len(changes),
            'raw': sum(len(row[3]) for row in prepared),
            'before': sum(row[5] for row in prepared),
            'after': sum(after[row[0]][4] if row[0] in after else row[5] for row in prepared),
        }, b''.join(row[6] for row in prepared)
    raise CommandError('Слишком много одновременных изменений страниц')


def _plan(conn, folder, identity):
    # Порядок идентификаторов TOAST приближённо соответствует порядку на диске.
    query = 'SELECT id, octet_length(body) FROM core_parsed_page ORDER BY id'
    if conn.info.server_version >= 180000:
        query = ('SELECT id, octet_length(body) FROM core_parsed_page '
                 'ORDER BY pg_column_toast_chunk_id(body), id')
    count = 0
    with conn.transaction(), conn.cursor(name='pages_plan', binary=True) as cur, \
            (folder / 'plan').open('wb') as out:
        cur.execute(query)
        for key, size in cur:
            out.write(_ITEM.pack(key, size))
            count += 1
    return dict(identity=identity, total=count, checked=0, updated=0, raw=0, before=0,
                after=0, vacuum_at=0, complete=False,
                plan_hash=hashlib.sha256((folder / 'plan').read_bytes()).hexdigest())


def _save(folder, state):
    temp = folder / 'progress.tmp'
    temp.write_text(json.dumps(state), encoding='utf-8')
    temp.replace(folder / 'progress.json')


def _batches(data, start, stop):
    batch = []
    size = 0
    for pos in range(start, stop):
        key, length = _ITEM.unpack_from(data, pos * _ITEM.size)
        if batch and (len(batch) >= 128 or size + length > _BATCH_BYTES):
            yield batch
            batch, size = [], 0
        batch.append(key)
        size += length
    if batch:
        yield batch


def _locations(conn):
    row = conn.execute("""
        SELECT current_database(), current_setting('data_directory'), c.oid,
               pg_tablespace_location(c.reltablespace)
        FROM pg_class c WHERE c.oid = 'core_parsed_page'::regclass
    """).fetchone()
    if not row:
        raise CommandError('Не найдена таблица страниц')
    db, directory, oid, location = row
    return [db, directory, oid], {Path(location or directory), Path(directory) / 'pg_wal'}


class Command(BaseCommand):
    help = 'Пересжать страницы на сервере PostgreSQL. Для долгого запуска нужна служба ОС.'
    requires_system_checks = []

    def add_arguments(self, parser):
        parser.add_argument('--resume', action='store_true')
        parser.add_argument('--limit', type=int, help='Число страниц в пробной порции')
        parser.add_argument('--workers', type=int, default=6)
        parser.add_argument('--reserve-gib', type=int, default=20)
        parser.add_argument('--vacuum-gib', type=int, default=24)

    def handle(self, *args, **opts):
        if not 1 <= opts['workers'] <= 16 or min(opts['reserve_gib'], opts['vacuum_gib']) < 1:
            raise CommandError('Проверьте число потоков и ограничения диска')
        if opts['limit'] is not None and opts['limit'] <= 0:
            raise CommandError('Размер порции должен быть положительным')
        conn = _connection()
        if not conn.execute("SELECT pg_try_advisory_lock(hashtext('core_parsed_page.zstd'))").fetchone()[0]:
            raise CommandError('Пересжатие уже запущено')
        try:
            self.stop = False
            previous = signal.signal(signal.SIGTERM, self._stop)
            try:
                self._run(conn, opts)
            finally:
                signal.signal(signal.SIGTERM, previous)
        finally:
            conn.close()

    def _stop(self, signum, frame):
        self.stop = True

    def _report(self, state, event):
        self.stdout.write(json.dumps(dict(state, event=event, time=int(time.time()))))
        self.stdout.flush()

    def _run(self, conn, opts):
        identity, disks = _locations(conn)
        folder = project_cache_dir() / 'parsed_page_zstd'
        folder.mkdir(exist_ok=True, mode=0o700)
        progress = folder / 'progress.json'
        if opts['resume']:
            state = json.loads(progress.read_text(encoding='utf-8'))
            if identity != state['identity']:
                raise CommandError('Контрольная точка принадлежит другой базе')
        elif progress.exists():
            raise CommandError('Есть контрольная точка. Используйте --resume.')
        else:
            state = _plan(conn, folder, identity)
            _save(folder, state)
        plan = (folder / 'plan').read_bytes()
        if hashlib.sha256(plan).hexdigest() != state['plan_hash']:
            raise CommandError('Повреждён план пересжатия')
        stop = min(state['total'], state['checked'] + (opts['limit'] or state['total']))
        self._report(state, 'start')
        last = time.monotonic()
        with ThreadPoolExecutor(opts['workers']) as pool, \
                ThreadPoolExecutor(2) as db, (folder / 'sha256.bin').open('a+b') as hashes:
            offset = _ENTRY.size * state['checked']
            if hashes.tell() < offset:
                raise CommandError('Неполный журнал контрольных сумм')
            hashes.truncate(offset)
            for group in _groups(_batches(plan, state['checked'], stop)):
                if self.stop:
                    self._report(state, 'paused')
                    return
                if any(shutil.disk_usage(d).free < opts['reserve_gib'] * _GIB for d in disks):
                    raise CommandError('Достигнут резерв свободного места. Пауза.')
                futures = [db.submit(_batch, ids, pool) for ids in group]
                for future in futures:
                    stats, digests = future.result()
                    hashes.write(digests)
                    hashes.flush()
                    for key, value in stats.items():
                        state[key] += value
                    _save(folder, state)
                if time.monotonic() - last >= 20:
                    self._report(state, 'progress')
                    last = time.monotonic()
                if state['before'] - state['vacuum_at'] >= opts['vacuum_gib'] * _GIB:
                    self._vacuum(conn, folder, state)
        if state['checked'] == state['total'] and not state['complete']:
            if state['before'] > state['vacuum_at'] and state['updated']:
                self._vacuum(conn, folder, state)
            state['complete'] = True
            _save(folder, state)
        self._report(state, 'complete' if state['complete'] else 'paused')

    def _vacuum(self, conn, folder, state):
        self._report(state, 'vacuum')
        conn.execute('VACUUM (INDEX_CLEANUP ON, PARALLEL 0) core_parsed_page')
        state['vacuum_at'] = state['before']
        _save(folder, state)
        self._report(state, 'vacuum_done')


def _groups(batches):
    pending = []
    for ids in batches:
        if len(ids) == 1:
            if pending:
                yield pending
                pending = []
            yield [ids]
        else:
            pending.append(ids)
            if len(pending) == 2:
                yield pending
                pending = []
    if pending:
        yield pending
