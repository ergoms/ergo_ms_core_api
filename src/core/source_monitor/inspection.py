"""Опрос активных и зарезервированных задач Celery для мониторов источников."""
import logging

logger = logging.getLogger('src.core.source_monitor')


def inspect_worker_tasks(app, *, destination: list[str] | None = None) -> list[dict] | None:
    """Возвращает запросы задач или None, если ни один воркер не ответил."""
    found = []
    replied = False
    for method in ('active', 'reserved'):
        try:
            # После таймаута inspect на соединении Redis может остаться ответ BRPOP.
            # Не возвращаем такое соединение в пул и не делим его со следующим опросом.
            with app.connection_for_read() as connection:
                inspector = app.control.inspect(
                    connection=connection, destination=destination, timeout=1.0,
                )
                buckets = getattr(inspector, method)()
        except Exception:
            logger.warning('Состояние очереди не прочиталось (%s)', method, exc_info=True)
            continue
        if buckets is None:
            continue
        replied = True
        for tasks in buckets.values():
            for item in tasks or []:
                if not isinstance(item, dict):
                    continue
                request = item.get('request') or item
                if not isinstance(request, dict):
                    continue
                name = request.get('name') or item.get('name')
                task_id = request.get('id') or item.get('id')
                if name and task_id:
                    found.append({**request, 'name': str(name), 'id': str(task_id)})
    return found if replied else None
