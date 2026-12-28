"""Постраничный ответ со счётчиком для выборок БД и готовых страниц поиска."""

from rest_framework.pagination import BasePagination
from rest_framework.response import Response

from src.core.search.limits import set_page_bounds, take_prefetched_search_page


class SearchPagination(BasePagination):
    page_size = 50
    page_query_param = 'page'
    page_size_query_param = 'page_size'
    max_page_size = 200

    def paginate_queryset(self, queryset, request, view=None):
        prefetched = take_prefetched_search_page(self, queryset, request, view)
        if prefetched is not None:
            return prefetched

        set_page_bounds(self, request, queryset.count(), prefetched=False)
        offset = (self.page_number - 1) * self.page_size
        return list(queryset[offset:offset + self.page_size])

    def get_paginated_response(self, data):
        return Response({
            'results': data,
            'count': self.total_count,
            'page': self.page_number,
            'page_size': self.page_size,
            'total_pages': self.total_pages,
            'has_next': self.has_next,
            'has_previous': self.has_previous,
        })

    def get_paginated_response_schema(self, schema):
        return {
            'type': 'object',
            'properties': {
                'results': schema,
                'count': {'type': 'integer'},
                'page': {'type': 'integer'},
                'page_size': {'type': 'integer'},
                'total_pages': {'type': 'integer'},
                'has_next': {'type': 'boolean'},
                'has_previous': {'type': 'boolean'},
            },
        }
