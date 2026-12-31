"""Server-only bridge. Each source resolver checks the caller and supplies a canonical media reference."""

from datetime import timedelta
from pathlib import Path, PurePosixPath
from uuid import UUID

from celery import shared_task
from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.utils import timezone

from core.shared.tools import ToolError
from core.shared.tools.events import node_name, record
from core.shared.tools.inventory import ROOT, local_operations, resolve_plan
from src.core.integrations import bridge
from src.core.integrations.models import ToolJob
from src.core.integrations.module_contracts import TOOLS_INPUTS, TOOLS_DESCRIBE, TOOLS_SUBMIT, TOOLS_STATUS, TOOLS_CANCEL
from src.core.utils.media_client import get_media_client, get_scratch_store

_ALLOWED = {'document.to_pdf', 'media.probe'}
_ACTIVE = ('queued', 'running')
_TIMEOUT = timedelta(minutes=5)


def _owner(user):
    if not getattr(user, 'is_authenticated', False) or not getattr(user, 'is_active', True):
        raise PermissionDenied
    if not getattr(user, 'public_id', None):
        raise PermissionDenied
    return UUID(str(user.public_id))


def _input(module, operation, source, user):
    allowed = bridge.all(TOOLS_INPUTS).get(module, ())
    if operation not in _ALLOWED or operation not in allowed:
        raise PermissionDenied
    resolved = bridge.call(f'{module}.tools.input', operation=operation, source=str(source), user=user)
    if not isinstance(resolved, (tuple, list)) or len(resolved) != 2 or not isinstance(resolved[0], str):
        raise PermissionDenied
    path, revision = resolved
    parts = PurePosixPath(path).parts
    if not parts or parts[0] != module or '..' in parts or '\\' in path or not revision:
        raise PermissionDenied
    return path, str(revision)


def _need(module, operation, plan):
    for tool in plan['tools']:
        for need in tool.get('consumers', []):
            if need['module'] == module and operation in need['operations']:
                return need
    raise PermissionDenied


def _route(module, operation):
    from celery_balance.cluster import connect, list_views, load_plan
    from celery_balance.settings import load_settings
    from runtime_requirements.routing import routing_plan
    plan = resolve_plan(ROOT)
    need = _need(module, operation, plan)
    required, assignments = routing_plan(ROOT, plan)
    settings = load_settings(ROOT)
    client = connect(ROOT) if settings.cluster_enabled else None
    views = list_views(client) if client else []
    for queue in need['queues']:
        ops = required.get(queue, set()) | {operation}
        if settings.cluster_enabled:
            for node in views:
                if node.node_id != assignments.get(queue, node.node_id) or not ops.issubset(node.operations):
                    continue
                overlay = load_plan(client, node.node_id) or {}
                if (overlay.get('queue_limits') or {}).get(queue, 0) > 0 and queue not in overlay.get('pause_queues', []):
                    return queue, assignments.get(queue, '')
        elif assignments.get(queue, node_name()) == node_name() and ops.issubset(local_operations()):
            return queue, node_name()
    raise ToolError('no_executor', 'Нет доступного исполнителя операции')


@bridge.provide_op(TOOLS_DESCRIBE)
def describe(*, module, user=None, user_id=None, user_public_id=None):
    _owner(user)
    available = set(local_operations())
    inputs = bridge.all(TOOLS_INPUTS).get(module, ())
    return [{'operation': op, 'local': op in available, 'required': need['required'],
             'submit': op in _ALLOWED and op in inputs}
            for tool in resolve_plan(ROOT)['tools'] for need in tool.get('consumers', [])
            if need['module'] == module for op in need['operations']]


def _snapshot(job):
    return {'id': str(job.pk), 'state': job.state, 'reason': job.reason, 'result': job.result}


def _expire(owner):
    ToolJob.objects.filter(owner=owner, state__in=_ACTIVE, deadline__lte=timezone.now()).update(
        state='failed', reason='executor_lost')


def _enqueue(job):
    try:
        execute.apply_async(args=[str(job.pk)], queue=job.queue, expires=job.deadline, retry=False)
    except Exception:
        ToolJob.objects.filter(pk=job.pk, state='queued').update(state='failed', reason='no_executor')
        record(job.operation, 'error', module=job.module, reason='no_executor', job_id=job.pk)


@bridge.provide_op(TOOLS_SUBMIT)
def submit(*, module, operation, source, request_id, user=None, user_id=None, user_public_id=None):
    owner = _owner(user)
    source = UUID(str(source))
    request_id = UUID(str(request_id))
    _, revision = _input(module, operation, source, user)
    with transaction.atomic():
        get_user_model().objects.select_for_update().get(public_id=owner, is_active=True)
        _expire(owner)
        key = dict(owner=owner, module=module, request_id=request_id)
        previous = ToolJob.objects.filter(**key).first()
        if previous:
            if (previous.source, previous.operation, previous.revision) != (source, operation, revision):
                raise ToolError('request_conflict', 'Ключ запроса уже связан с другими данными')
            return _snapshot(previous)
        if ToolJob.objects.filter(owner=owner, state__in=_ACTIVE).count() >= 4:
            raise ToolError('quota_exceeded', 'Дождитесь завершения активных операций')
        queue, node = _route(module, operation)
        job = ToolJob.objects.create(**key, source=source, revision=revision, operation=operation,
                                     queue=queue, node=node, deadline=timezone.now() + _TIMEOUT)
        transaction.on_commit(lambda: _enqueue(job))
    job.refresh_from_db()
    return _snapshot(job)


def _owned(user, module, job_id):
    owner = _owner(user)
    _expire(owner)
    job = ToolJob.objects.filter(module=module, id=UUID(str(job_id)), owner=owner).first()
    if not job:
        raise PermissionDenied
    _, revision = _input(module, job.operation, job.source, user)
    if revision != job.revision:
        raise PermissionDenied
    return job


@bridge.provide_op(TOOLS_STATUS)
def status(*, module, job_id, user=None, user_id=None, user_public_id=None):
    return _snapshot(_owned(user, module, job_id))


@bridge.provide_op(TOOLS_CANCEL)
def cancel(*, module, job_id, user=None, user_id=None, user_public_id=None):
    job = _owned(user, module, job_id)
    ToolJob.objects.filter(pk=job.pk, state__in=_ACTIVE).update(state='cancelled')
    job.refresh_from_db()
    return _snapshot(job)


def _source(job):
    user = get_user_model().objects.get(public_id=job.owner, is_active=True)
    path, revision = _input(job.module, job.operation, job.source, user)
    if revision != job.revision:
        raise ToolError('source_changed', 'Документ изменён')
    return path


def _process(job, media, work):
    from core.shared.tools import documents, video
    source = _source(job)
    if media.size(source) > 2 * 1024**3:
        raise ToolError('quota_exceeded', 'Размер файла превышает лимит')
    local = media.localize(source)
    try:
        kwargs = dict(module=job.module, job_id=str(job.pk))
        if job.operation == 'media.probe':
            return video.probe(Path(local.path), **kwargs), None
        if job.operation == 'document.to_pdf':
            pdf, = documents.to_pdf([Path(local.path)], output_dir=work, **kwargs)
            return {}, pdf
        raise PermissionDenied
    finally:
        if local.cached:
            local.release()


@shared_task(name='core.tools.execute', ignore_result=True, time_limit=300)
def execute(job_id):
    """Atomic claim and conditional publication. A cancelled or expired task cannot overwrite a result."""
    if not ToolJob.objects.filter(id=job_id, state='queued', deadline__gt=timezone.now()).update(
        state='running', deadline=timezone.now() + _TIMEOUT,
    ):
        return
    job = ToolJob.objects.get(id=job_id)
    running = ToolJob.objects.filter(id=job_id, state='running')
    uploaded = None
    try:
        if job.version != 1 or (job.node and job.node != node_name()):
            raise ToolError('no_executor', 'Неверный исполнитель')
        need = _need(job.module, job.operation, resolve_plan(ROOT))
        if job.queue not in need['queues'] or job.operation not in local_operations():
            raise ToolError('tool_missing', 'Операция недоступна на узле')
        media = get_media_client()
        with get_scratch_store().session('tool') as work:
            result, output = _process(job, media, work)
            _source(job)
            if output:
                uploaded = media.commit_local(str(output), f'{job.module}/tools/{job.owner}/{job.pk}.pdf')
                result = {'media': uploaded}
            if running.filter(deadline__gt=timezone.now()).update(state='success', node=node_name(), result=result):
                uploaded = None
                return
            reason = 'executor_lost'
    except Exception as exc:
        reason = exc.code if isinstance(exc, ToolError) else 'execution_failed'
    finally:
        if uploaded:
            try:
                media.delete(uploaded)
            except Exception:
                record(job.operation, 'error', module=job.module, reason='cleanup_failed', job_id=job_id)
    running.update(state='failed', reason=reason)
    record(job.operation, 'error', module=job.module, reason=reason, job_id=job_id)
