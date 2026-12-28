from unittest.mock import patch

from django.conf import settings
from django.db import connection
from django.test import SimpleTestCase, TestCase
from django.urls import include, path, reverse
from sqlalchemy import literal, select

from core.shared.page_codec import decode_page, is_encoded
from src.core.utils.auto_api.discovered_urls_cache import _url_fingerprint
from src.core.utils.database.main import DjangoSAExecutor
from src.core.utils.models import ParsedPage


class UrlDiscoveryRegressionTests(SimpleTestCase):
    def test_including_api_urls_does_not_add_an_implicit_namespace(self):
        urls = (path('api/', include('src.config.urls')),)
        self.assertEqual(reverse('jupyter-access', urlconf=urls), '/api/internal/jupyter-access/')

    def test_discovery_cache_separates_installed_app_sets(self):
        with patch.object(settings, 'INSTALLED_APPS', ['django.contrib.auth']):
            first = _url_fingerprint()
        with patch.object(settings, 'INSTALLED_APPS', ['django.contrib.auth', 'django.contrib.contenttypes']):
            second = _url_fingerprint()
        self.assertNotEqual(first['installed_apps'], second['installed_apps'])


class DatabaseLiteralRegressionTests(TestCase):
    def test_literal_and_parameterized_queries_return_the_same_percent_and_quote(self):
        statement = select(literal("100% готово, O'Brien"))
        for literal_binds in (True, False):
            with self.subTest(literal_binds=literal_binds):
                row = DjangoSAExecutor.fetchone(statement, literal_binds=literal_binds)
                self.assertEqual(row[0], "100% готово, O'Brien")


class ParsedPageSchemaTests(TestCase):
    def test_orm_accepts_old_body_and_writes_zstandard(self):
        body = b'<html>legacy</html>' * 1024
        with connection.cursor() as cursor:
            cursor.execute('INSERT INTO core_parsed_page (path, body) VALUES (%s, %s)', ['old', body])
        page = ParsedPage.objects.get(path='old')
        self.assertEqual(page.body, body)
        page.save()
        with connection.cursor() as cursor:
            cursor.execute('SELECT body FROM core_parsed_page WHERE path = %s', ['old'])
            stored = bytes(cursor.fetchone()[0])
        self.assertTrue(is_encoded(stored))
        self.assertEqual(decode_page(stored), body)
        self.assertEqual(ParsedPage.objects.get(path='old').body, body)

    def test_body_round_trip_and_postgresql_compression(self):
        body = b'<p>test</p>' * 1024
        ParsedPage.objects.create(path='demo/page', body=body)
        self.assertEqual(bytes(ParsedPage.objects.get(path='demo/page').body), body)
        if connection.vendor == 'postgresql' and connection.pg_version >= 140000:
            with connection.cursor() as cursor:
                cursor.execute(
                    "SELECT attcompression FROM pg_attribute "
                    "WHERE attrelid = %s::regclass AND attname = 'body'",
                    [ParsedPage._meta.db_table],
                )
                self.assertEqual(cursor.fetchone(), ('p',))
