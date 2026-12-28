from src.core.settings.models import UserAvatar


def get_user_avatar_url(user) -> str | None:
    try:
        avatar = user.avatar
    except UserAvatar.DoesNotExist:
        avatar = None
    if avatar and avatar.image:
        return avatar.image.url
    return None
