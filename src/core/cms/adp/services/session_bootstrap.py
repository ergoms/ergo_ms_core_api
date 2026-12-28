"""Сборка ответа session-bootstrap одним проходом."""

from django.conf import settings
from django.contrib.auth import get_user_model

from src.core.cms.adp.menu.menu_cache import get_user_menu_payload
from src.core.cms.adp.models import UserProfile
from src.core.cms.adp.serializers import (
    CMSUserBasicSerializer,
    CMSUserMenuSerializer,
    CMSUserProfileSerializer,
)
from src.core.cms.adp.services.permissions import PermissionService
from src.core.cms.adp.services.permissions_snapshot_cache import get_user_permissions_payload
from src.core.settings.services.user_avatar import get_user_avatar_url
from src.config.version import get_system_version

User = get_user_model()


def build_realtime_config_payload() -> dict:
    """Тот же контракт, что GET /api/realtime/config/."""
    return {
        'transport': getattr(settings, 'REALTIME_TRANSPORT', 'websocket'),
        'capabilities': getattr(settings, 'REALTIME_CAPABILITIES', {}),
        'sse_keepalive_interval': getattr(settings, 'REALTIME_SSE_KEEPALIVE_INTERVAL', 25),
        'poll_intervals': {
            'presence': getattr(settings, 'REALTIME_POLL_PRESENCE_INTERVAL', 45),
            'notifications': getattr(settings, 'REALTIME_POLL_NOTIFICATIONS_INTERVAL', 15),
            'admin_presence': getattr(settings, 'REALTIME_POLL_ADMIN_PRESENCE_INTERVAL', 10),
            'chat': getattr(settings, 'REALTIME_POLL_MESSENGER_INTERVAL', 5),
        },
    }


def _serialize_profile(user) -> dict:
    """Профиль без get_or_create — adp_profile может отсутствовать."""
    data = CMSUserBasicSerializer(user).data
    profile = UserProfile.objects.filter(user_id=user.pk).first()
    data['adp_profile'] = CMSUserProfileSerializer(profile).data if profile else None
    return data


def build_permissions_snapshot_payload(user, session_claims=None) -> dict:
    """Тот же контракт, что GET /api/cms/adp/my-permissions/."""
    return get_user_permissions_payload(user, session_claims=session_claims)


def build_site_theme_payload(user):
    """Пара light+dark эффективной палитры — тот же контракт, что GET settings/themes/active/."""
    from src.core.settings.models import Theme
    from src.core.settings.services.site_theme_pairs import build_site_theme_pair
    from src.core.settings.services.user_theme_preference import get_effective_site_theme

    if user is None:
        return None
    effective = get_effective_site_theme(user)
    if effective is None:
        return None
    return build_site_theme_pair(
        Theme.objects.filter(module_key__isnull=True),
        effective,
    )


def build_session_bootstrap_payload(user, session_claims=None) -> dict:
    """Агрегированные данные для холодного старта клиента."""
    return build_session_bootstrap_by_id(user.pk, session_claims=session_claims)


def build_session_bootstrap_by_id(user_id, session_claims=None) -> dict:
    """Загружаем пользователя с аватаром одной выборкой, в том числе при refresh."""
    user = (
        User.objects
        .select_related('avatar')
        .filter(pk=user_id)
        .first()
    )
    if user is None:
        return {}

    return {
        'user': CMSUserMenuSerializer(user).data,
        'menu': get_user_menu_payload(user, session_claims=session_claims),
        'profile': _serialize_profile(user),
        'avatar_url': get_user_avatar_url(user),
        'access_to_panel': PermissionService.can_access_admin_panel(user),
        'permissions': build_permissions_snapshot_payload(user, session_claims=session_claims),
        'realtime': build_realtime_config_payload(),
        'system_version': get_system_version(),
        'site_theme': build_site_theme_payload(user),
    }
