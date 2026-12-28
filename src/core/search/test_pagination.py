"""Контракт API журналов для обычной выборки и готовой страницы поиска."""

from types import SimpleNamespace
from unittest.mock import Mock

from django.test import SimpleTestCase

from src.core.audit.pagination import AuditPagination
from src.core.client_monitor.pagination import ClientMonitorPagination
from src.core.search.limits import SEARCH_ID_LIMIT, page_from_request


class JournalPaginationTests(SimpleTestCase):
    paginators = (AuditPagination, ClientMonitorPagination)

    def test_queryset_returns_last_page_and_count_before_slicing(self):
        for paginator_type in self.paginators:
            with self.subTest(paginator=paginator_type.__name__):
                paginator = paginator_type()
                queryset = Mock()
                queryset.count.return_value = 51
                queryset.__getitem__ = Mock(return_value=[51])
                request = SimpleNamespace(query_params={'page': '9'})
                page = paginator.paginate_queryset(queryset, request)
                queryset.count.assert_called_once_with()
                queryset.__getitem__.assert_called_once_with(slice(50, 100))
                self.assertEqual(paginator.get_paginated_response(page).data, {
                    'results': [51], 'count': 51, 'page': 2, 'page_size': 50,
                    'total_pages': 2, 'has_next': False, 'has_previous': True,
                })

    def test_search_does_not_count_or_slice_the_page_again(self):
        for paginator_type in self.paginators:
            for number, rows, total in ((2, [51], 51), (9, [], 51), (1, [], 0)):
                with self.subTest(paginator=paginator_type.__name__, number=number):
                    paginator = paginator_type()
                    request = SimpleNamespace(query_params={'page': str(number)})
                    view = SimpleNamespace(_search_total=total)
                    page = paginator.paginate_queryset(iter(rows), request, view)
                    data = paginator.get_paginated_response(page).data
                    self.assertEqual(data['results'], rows)
                    self.assertEqual(data['page'], number)
                    self.assertEqual(data['count'], total)
                    self.assertEqual(data['total_pages'], 2 if total else 1)

    def test_page_bounds_match_search_and_schema_matches_response(self):
        for paginator_type in self.paginators:
            for raw, expected in (('-8', 1), ('0', 1), ('bad', 50), ('', 50), ('99999', 200)):
                with self.subTest(paginator=paginator_type.__name__, size=raw):
                    request = SimpleNamespace(query_params={'page': 'invalid', 'page_size': raw})
                    paginator = paginator_type()
                    params = page_from_request(request, default_page_size=50, max_page_size=200)
                    self.assertEqual(params, (1, expected))
                    page = paginator.paginate_queryset(iter([]), request, SimpleNamespace(_search_total=0))
                    data = paginator.get_paginated_response(page).data
                    self.assertEqual((data['page'], data['page_size']), params)
                    schema = paginator.get_paginated_response_schema({'type': 'array'})
                    self.assertEqual(set(schema['properties']), set(data))
                    self.assertEqual(schema['properties']['results'], {'type': 'array'})

    def test_search_still_limits_the_number_of_ids(self):
        request = SimpleNamespace(query_params={'page_size': '99999'})
        self.assertEqual(page_from_request(request, default_page_size=50, max_page_size=9999), (1, SEARCH_ID_LIMIT))
