"""Сборка дерева меню пользователя без N+1 запросов."""

from collections import defaultdict

from .access import MenuAccessChecker
from .models import MenuItem


def has_menu_target(node: dict) -> bool:
    # У внешних ссылок и боковых панелей нет имени маршрута.
    return bool(
        node.get('children')
        or node.get('route_name')
        or (node.get('item_type') == 'offcanvas' and node.get('page'))
        or (node.get('item_type') == 'external' and node.get('external_url'))
    )


def _serialize_menu_item(item: MenuItem) -> dict:
    return {
        'id': str(item.public_id),
        'catalog_key': item.catalog_key,
        'name': item.name,
        'route_name': item.route_name,
        'icon': item.icon,
        'item_type': item.item_type,
        'page': item.page,
        'external_url': item.external_url,
        'order': item.order,
        'children': [],
    }


def _build_node(item: MenuItem, children_by_parent: dict, checker: MenuAccessChecker) -> dict | None:
    if not checker.can_see(item):
        return None
    node = _serialize_menu_item(item)
    for child in children_by_parent.get(item.id, []):
        child_node = _build_node(child, children_by_parent, checker)
        if child_node is not None:
            node['children'].append(child_node)
    return node if has_menu_target(node) else None


def build_user_menu_items(user, session_claims=None, *, checker=None) -> list[dict]:
    """Возвращает отфильтрованное дерево меню для пользователя."""
    items = list(
        MenuItem.objects
        .filter(is_active=True)
        .select_related('parent')
        .prefetch_related('allowed_roles', 'allowed_role_groups')
        .order_by('order', 'name')
    )

    children_by_parent: dict[int | None, list[MenuItem]] = defaultdict(list)
    for item in items:
        children_by_parent[item.parent_id].append(item)

    if checker is None:
        checker = MenuAccessChecker(user, session_claims=session_claims)

    menu_tree = []
    for item in children_by_parent.get(None, []):
        node = _build_node(item, children_by_parent, checker)
        if node is not None:
            menu_tree.append(node)

    return menu_tree
