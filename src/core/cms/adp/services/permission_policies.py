"""Проверка URL и API по политикам роли и групп пользователя."""

from __future__ import annotations

import re

from django.contrib.auth import get_user_model
from django.db.models import Q

from src.config.security_profile_runtime import adp_default_view_grants
from src.core.cms.adp.middleware.permission_request_cache import get_request_permission_cache
from src.core.cms.adp.models import Policy, UserRole
from src.core.cms.adp.services.jwt_claims_permissions import jwt_claims_on_module, remote_check_api_access

User = get_user_model()


class PermissionPolicies:
    """Методы PermissionService для маршрутов и политик доступа."""

    @staticmethod
    def _get_policies_for_user(user: User, user_role: UserRole, policy_type: str) -> list:
        cache = get_request_permission_cache()
        cache_key = f'{policy_type}_policies:{user.pk}'
        if cache_key in cache:
            return cache[cache_key]

        policies = list(
            Policy.objects.filter(
                role=user_role.role,
                policy_type=policy_type,
                is_active=True,
            )
        )
        group_ids = [
            group.id
            for group in user_role.role_groups.all()
            if group.is_active
        ]
        if group_ids:
            policies.extend(
                Policy.objects.filter(
                    role_group_id__in=group_ids,
                    policy_type=policy_type,
                    is_active=True,
                )
            )
        cache[cache_key] = policies
        return policies

    @classmethod
    def _get_url_policies_for_user(cls, user: User, user_role: UserRole) -> list:
        return cls._get_policies_for_user(user, user_role, 'url')

    @classmethod
    def _get_api_policies_for_user(cls, user: User, user_role: UserRole) -> list:
        return cls._get_policies_for_user(user, user_role, 'api')

    @classmethod
    def check_url_access(cls, user: User, url_path: str) -> bool:
        """
        Проверить доступ пользователя к URL.

        Иерархия прав:
        1. Администратор → полный доступ ко всему
        2. Пользователь (базовая роль) → доступ разрешён по умолчанию
        3. Ролевые группы → могут ограничивать (deny) или явно разрешать (allow) доступ
        4. Политики применяются по приоритету (высший приоритет побеждает)

        Args:
            user: Пользователь
            url_path: Путь URL для проверки

        Returns:
            True если доступ разрешен, False если запрещен
        """
        # Администраторы имеют доступ ко всем URL
        if cls.is_admin(user):
            return True

        # Получаем роль пользователя (автоматически назначается "Пользователь" если нет)
        user_role = cls.get_user_role(user)
        if not user_role:
            return False

        policies = cls._get_url_policies_for_user(user, user_role)

        for policy in sorted(policies, key=lambda p: p.priority, reverse=True):
            # API-пути не участвуют в клиентском URL-ACL (даже если попали в старые записи)
            if cls._is_api_resource_path(policy.resource_path):
                continue
            if cls._match_url_pattern(url_path, policy.resource_path, policy.is_pattern):
                # Найдено совпадение — возвращаем результат политики
                return policy.action == 'allow'

        # Если не найдено подходящих политик:
        # Для роли "Пользователь" — разрешаем доступ по умолчанию (базовый просмотр)
        # Это обеспечивает концепцию "пользователь видит всё, группы ограничивают"
        if user_role.role.name == cls.DEFAULT_ROLE_NAME:
            return True

        # Для других ролей — запрещаем по умолчанию
        return False

    @staticmethod
    def _is_api_resource_path(path: str) -> bool:
        value = (path or '').strip()
        return (
            value == '/api'
            or value.startswith('/api/')
            or value.startswith('/api*')
        )

    @classmethod
    def check_api_access(cls, user: User, api_path: str) -> bool:
        """
        Проверить доступ пользователя к API path (Policy policy_type='api').

        Семантика как у check_url_access: admin → allow; match по priority;
        роль «Пользователь» без match → allow; иначе deny.
        """
        if cls.is_admin(user):
            return True
        if jwt_claims_on_module():
            req_cache = get_request_permission_cache()
            cache_key = f'api_access:{getattr(user, "pk", None)}:{api_path}'
            if cache_key in req_cache:
                return req_cache[cache_key]
            result = remote_check_api_access(user, api_path)
            req_cache[cache_key] = result
            return result

        user_role = cls.get_user_role(user)
        if not user_role:
            return False

        policies = cls._get_api_policies_for_user(user, user_role)

        for policy in sorted(policies, key=lambda p: p.priority, reverse=True):
            # Клиентские Vue-пути не режут HTTP API
            if not cls._is_api_resource_path(policy.resource_path):
                continue
            if cls._match_url_pattern(api_path, policy.resource_path, policy.is_pattern):
                return policy.action == 'allow'

        if user_role.role.name == cls.DEFAULT_ROLE_NAME:
            return True

        return False

    @classmethod
    def _match_url_pattern(cls, url_path: str, pattern: str, is_pattern: bool) -> bool:
        """
        Проверить соответствие URL шаблону.

        Args:
            url_path: Проверяемый URL
            pattern: Шаблон для сравнения
            is_pattern: Использовать ли wildcards

        Returns:
            True если URL соответствует шаблону
        """
        if not is_pattern:
            return url_path == pattern

        # Пресет «весь модуль» — `/path/**`. Иначе `**` → `/.*` и хаб `/path` не закрывается.
        if pattern.endswith('/**'):
            stem = cls._wildcard_to_regex_body(pattern[:-3])
            regex_pattern = f'^{stem}(?:/.*)?$'
        else:
            regex_pattern = f'^{cls._wildcard_to_regex_body(pattern)}$'

        return bool(re.match(regex_pattern, url_path))

    @staticmethod
    def _wildcard_to_regex_body(pattern: str) -> str:
        return (
            pattern.replace('**', '<<<DOUBLE_STAR>>>')
            .replace('*', '[^/]+')
            .replace('<<<DOUBLE_STAR>>>', '.*')
        )

    @classmethod
    def _denied_api_paths_for_role(cls, user_role, role_groups) -> list:
        group_ids = tuple(sorted(group.id for group in role_groups))
        cache = get_request_permission_cache().get('denied_api_paths')
        key = (user_role.role.pk, group_ids)
        if cache is not None and key in cache:
            return list(cache[key])

        query = Q(is_active=True, policy_type='api', action='deny') & (
            Q(role=user_role.role) | Q(role_group_id__in=group_ids)
        )
        paths = []
        for path in Policy.objects.filter(query).values_list('resource_path', flat=True):
            if cls._is_api_resource_path(path):
                paths.append(path)
        if cache is not None:
            cache[key] = tuple(paths)
        return paths

    @classmethod
    def _api_deny_covers_module(cls, user_role, role_groups, module_name: str) -> bool:
        """True, если deny policy_type=api закрывает /api/<module>/."""
        slug = (module_name or '').strip('/')
        if not slug:
            return False
        api_path = f'/api/{slug}/'
        for deny_path in cls._denied_api_paths_for_role(user_role, role_groups):
            is_pattern = '*' in (deny_path or '')
            if cls._match_url_pattern(api_path, deny_path, is_pattern):
                return True
        return False

    @classmethod
    def _default_role_can_view_module(cls, user_role, module_name: str) -> bool:
        """
        _view для роли «Пользователь» без групп.

        granted — все модули. denied — только те, которые ACL API не закрыл.
        """
        if adp_default_view_grants() == 'granted':
            return True
        return not cls._api_deny_covers_module(user_role, [], module_name)
