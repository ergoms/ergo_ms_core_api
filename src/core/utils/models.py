"""Страница, которую открыл парсер."""

from django.db import models

from core.shared.page_codec import decode_page, encode_page


class PageBodyField(models.BinaryField):
    def deconstruct(self):
        # В схеме остаётся стандартное двоичное поле, меняется только кодек.
        name, _, args, kwargs = super().deconstruct()
        return name, 'django.db.models.BinaryField', args, kwargs

    def from_db_value(self, value, expression, connection):
        return None if value is None else decode_page(bytes(value))

    def get_prep_value(self, value):
        value = super().get_prep_value(value)
        return None if value is None else encode_page(bytes(value))


class ParsedPage(models.Model):
    """Полный файл страницы. Путь тот же, что был у файла в media."""

    path = models.TextField()
    body = PageBodyField()

    class Meta:
        db_table = 'core_parsed_page'
        constraints = [
            models.UniqueConstraint(fields=['path'], name='parsed_page_path'),
        ]
