"""Предел id, которые поиск подставляет в queryset, и страница из query."""

from __future__ import annotations

from math import ceil

SEARCH_ID_LIMIT = 1000


def page_from_request(
    request, *, default_page_size: int, max_page_size: int,
    page_param: str = 'page', size_param: str = 'page_size',
) -> tuple[int, int]:
    """page и page_size запроса, не шире лимита поиска и пагинации списка."""
    params = getattr(request, 'query_params', None)
    raw_page = params.get(page_param) if params is not None else None
    raw_size = params.get(size_param) if params is not None else None
    try:
        page_number = int(raw_page or 1)
    except (TypeError, ValueError):
        page_number = 1
    try:
        size = int(raw_size if raw_size not in (None, '') else default_page_size)
    except (TypeError, ValueError):
        size = default_page_size
    page_number = max(1, page_number)
    size = max(1, min(size, max_page_size, SEARCH_ID_LIMIT))
    return page_number, size


def set_page_bounds(paginator, request, total: int, *, prefetched: bool) -> None:
    """У готовой страницы поиска сохраняем фактический номер для повторного запроса клиента."""
    number, size = page_from_request(
        request,
        default_page_size=paginator.page_size,
        max_page_size=paginator.max_page_size,
        page_param=paginator.page_query_param,
        size_param=paginator.page_size_query_param,
    )
    pages = max(1, ceil(total / size))
    if not prefetched:
        number = min(number, pages)
    paginator.total_count = total
    paginator.has_next = number < pages
    paginator.has_previous = number > 1
    paginator.page_number = number
    paginator.page_size = size
    paginator.total_pages = pages
    paginator.request = request


def take_prefetched_search_page(paginator, queryset, request, view):
    """Поиск вернул только id этой страницы. Повторный срез потерял бы результаты."""
    total = getattr(view, '_search_total', None)
    if total is None:
        return None
    set_page_bounds(paginator, request, int(total), prefetched=True)
    return list(queryset)
