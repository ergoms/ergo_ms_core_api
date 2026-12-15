"""Сборка пар палитр сайта (light + dark) по theme_pair.

Аналог module_theme_sets.py, но для тем сайта (module_key пуст). Тема без
theme_pair (кастомная, без связки) представляется как «пара из одного
варианта» — второй слот остаётся пустым.
"""

from __future__ import annotations

from src.core.settings.serializers import ThemeSerializer


def pair_key_for_theme(theme) -> str:
    """Ключ группировки: theme_pair или синтетический — для тем без пары."""
    key = (theme.theme_pair or '').strip()
    return key or f'theme-{theme.pk}'


def build_site_theme_pair(queryset, theme) -> dict:
    """Пара для конкретной темы сайта: light+dark по theme_pair, либо одиночный вариант."""
    key = (theme.theme_pair or '').strip()
    variants = {}
    if key:
        for variant in queryset.filter(module_key__isnull=True, theme_pair=key):
            variants.setdefault(variant.base_theme, variant)
    return _serialize_pair(theme, variants, ThemeSerializer())


def _serialize_pair(theme, variants, serializer: ThemeSerializer) -> dict:
    if not (theme.theme_pair or '').strip():
        variants = {theme.base_theme: theme}
    light = variants.get('light')
    dark = variants.get('dark')

    display_name = light.name if light else (dark.name if dark else theme.name)

    return {
        'pair_key': pair_key_for_theme(theme),
        'name': display_name,
        'is_default': bool((light and light.is_default) or (dark and dark.is_default)),
        'is_available': bool((light and light.is_available) or (dark and dark.is_available)),
        'is_system': bool((light and light.is_system) or (dark and dark.is_system)),
        'variants': {
            'light': serializer.to_representation(light) if light else None,
            'dark': serializer.to_representation(dark) if dark else None,
        },
    }


def list_site_theme_pairs(queryset) -> list[dict]:
    """Группирует темы сайта в пары для каталога быстрого выбора."""
    first_by_key = {}
    variants = {}
    for theme in queryset.order_by('-is_default', '-is_system', 'name'):
        first_by_key.setdefault(pair_key_for_theme(theme), theme)
        if theme.module_key is None and theme.theme_pair:
            # В порядке каталога первая палитра каждого вида имеет приоритет.
            variants.setdefault(theme.theme_pair, {}).setdefault(theme.base_theme, theme)

    serializer = ThemeSerializer()
    return [
        _serialize_pair(theme, variants.get(key, {}), serializer)
        for key, theme in first_by_key.items()
    ]
