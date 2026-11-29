"""Страница, которую открыл парсер. Тело лежит в базе и сжимается PostgreSQL."""

from django.db import models


class ParsedPage(models.Model):
    """Полный файл страницы. Путь тот же, что был у файла в media."""

    path = models.TextField()
    body = models.BinaryField()

    class Meta:
        db_table = 'core_parsed_page'
        constraints = [
            models.UniqueConstraint(fields=['path'], name='parsed_page_path'),
        ]
