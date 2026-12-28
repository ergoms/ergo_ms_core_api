"""Чтение отдельных значений конфигурации без импорта модуля и запуска Django."""

import ast


def literal_string(node: ast.AST | None) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value.strip() or None
    return None


def positive_int(raw: object) -> int | None:
    """Положительный лимит из YAML или None, если лимит не задан."""
    try:
        value = int(raw)
    except (TypeError, ValueError, OverflowError):
        return None
    return value if value > 0 else None
