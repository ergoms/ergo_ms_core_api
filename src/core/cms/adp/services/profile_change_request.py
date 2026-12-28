"""
Сервис заявок пользователей на изменение email, ФИО и телефона.
"""

import re

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError as DjangoValidationError
from django.core.validators import validate_email
from django.db import transaction
from django.utils import timezone
from django.utils.translation import gettext as _, gettext_lazy as _lazy

from src.core.cms.adp.models import UserProfile, UserProfileChangeRequest
from src.core.cms.adp.services.profile_settings import ProfileSettingsService
from src.core.cms.adp.services.registration import RegistrationService

User = get_user_model()
_PHONE_PATTERN = re.compile(r'^[\+]?[\d\s().-]{7,20}$')


class ProfileChangeRequestService:
    PENDING_EXISTS_MESSAGE = _lazy('У вас уже есть заявка на рассмотрении.')
    NOT_ALLOWED_MESSAGE = _lazy('Заявки на изменение данных недоступны: редактирование разрешено.')
    NO_CHANGES_MESSAGE = _lazy('Новые данные совпадают с текущими.')
    ALREADY_REVIEWED_MESSAGE = _lazy('Заявка уже обработана.')
    INVALID_EMAIL_MESSAGE = _lazy('Укажите корректный email.')
    INVALID_PHONE_MESSAGE = _lazy('Некорректный формат телефона.')

    @staticmethod
    def is_request_flow_enabled(user=None) -> bool:
        if ProfileSettingsService.is_self_fio_edit_enabled():
            return False
        if user is None:
            return True
        return not ProfileSettingsService.can_user_edit_fio(user)

    @staticmethod
    def normalize_name_part(value) -> str:
        return '' if value is None else str(value).strip()

    normalize_phone = normalize_name_part

    @classmethod
    def normalize_email(cls, value) -> str:
        return cls.normalize_name_part(value).lower()

    @classmethod
    def _profile_data(cls, *, email, first_name, last_name, middle_name, phone) -> dict[str, str]:
        return {
            'email': cls.normalize_email(email),
            'first_name': cls.normalize_name_part(first_name),
            'last_name': cls.normalize_name_part(last_name),
            'middle_name': cls.normalize_name_part(middle_name),
            'phone': cls.normalize_phone(phone),
        }

    @classmethod
    def get_user_profile_data(cls, user: User) -> dict[str, str]:
        return cls._profile_data(
            email=user.email,
            first_name=user.first_name,
            last_name=user.last_name,
            middle_name=getattr(user, 'middle_name', ''),
            phone=getattr(getattr(user, 'adp_profile', None), 'phone', ''),
        )

    @classmethod
    def profile_data_differs(cls, user: User, *, email, first_name, last_name, middle_name, phone) -> bool:
        return cls.get_user_profile_data(user) != cls._profile_data(
            email=email, first_name=first_name, last_name=last_name, middle_name=middle_name, phone=phone,
        )

    @staticmethod
    def validate_requested_email(email: str, *, exclude_user_id: int | None = None) -> str:
        normalized = ProfileChangeRequestService.normalize_email(email)
        if not normalized:
            raise ValueError(ProfileChangeRequestService.INVALID_EMAIL_MESSAGE)
        try:
            validate_email(normalized)
        except DjangoValidationError as exc:
            raise ValueError(ProfileChangeRequestService.INVALID_EMAIL_MESSAGE) from exc

        uniqueness_error = RegistrationService.validate_email_uniqueness(
            normalized,
            exclude_user_id=exclude_user_id,
        )
        if uniqueness_error:
            raise ValueError(uniqueness_error)
        return normalized

    @staticmethod
    def validate_requested_phone(phone: str) -> str:
        normalized = ProfileChangeRequestService.normalize_phone(phone)
        if not normalized:
            return ''
        compact = normalized.replace(' ', '')
        if not _PHONE_PATTERN.match(compact):
            raise ValueError(ProfileChangeRequestService.INVALID_PHONE_MESSAGE)
        return normalized

    @staticmethod
    def has_pending_request(user: User) -> bool:
        return UserProfileChangeRequest.objects.filter(
            user=user,
            status=UserProfileChangeRequest.STATUS_PENDING,
        ).exists()

    @staticmethod
    def create_request(
        user: User,
        *,
        email: str,
        first_name: str,
        last_name: str,
        middle_name: str,
        phone: str = '',
        comment: str = '',
    ):
        if not ProfileChangeRequestService.is_request_flow_enabled(user):
            raise ValueError(ProfileChangeRequestService.NOT_ALLOWED_MESSAGE)

        normalized_email = ProfileChangeRequestService.validate_requested_email(
            email,
            exclude_user_id=user.pk,
        )
        normalized_phone = ProfileChangeRequestService.validate_requested_phone(phone)
        normalized = ProfileChangeRequestService._profile_data(
            email=normalized_email, first_name=first_name, last_name=last_name,
            middle_name=middle_name, phone=normalized_phone,
        )
        if not normalized['first_name'] and not normalized['last_name']:
            raise ValueError(_('Укажите имя или фамилию.'))

        if ProfileChangeRequestService.get_user_profile_data(user) == normalized:
            raise ValueError(ProfileChangeRequestService.NO_CHANGES_MESSAGE)

        if ProfileChangeRequestService.has_pending_request(user):
            raise ValueError(ProfileChangeRequestService.PENDING_EXISTS_MESSAGE)

        return UserProfileChangeRequest.objects.create(
            user=user, comment=(comment or '').strip(), **normalized,
        )

    @staticmethod
    @transaction.atomic
    def approve_request(request_obj: UserProfileChangeRequest, reviewer: User):
        if request_obj.status != UserProfileChangeRequest.STATUS_PENDING:
            raise ValueError(ProfileChangeRequestService.ALREADY_REVIEWED_MESSAGE)

        user = User.objects.select_for_update().get(pk=request_obj.user_id)
        normalized_email = ProfileChangeRequestService.validate_requested_email(
            request_obj.email,
            exclude_user_id=user.pk,
        )
        normalized_phone = ProfileChangeRequestService.validate_requested_phone(request_obj.phone)
        user.email = normalized_email
        user.first_name = request_obj.first_name
        user.last_name = request_obj.last_name
        user.middle_name = request_obj.middle_name
        user.save(update_fields=['email', 'first_name', 'last_name', 'middle_name'])

        profile, _ = UserProfile.objects.get_or_create(user=user)
        profile.phone = normalized_phone or None
        profile.save(update_fields=['phone'])

        request_obj.status = UserProfileChangeRequest.STATUS_APPROVED
        request_obj.reviewed_by = reviewer
        request_obj.reviewed_at = timezone.now()
        request_obj.save(update_fields=['status', 'reviewed_by', 'reviewed_at'])
        return request_obj

    @staticmethod
    @transaction.atomic
    def reject_request(
        request_obj: UserProfileChangeRequest,
        reviewer: User,
        admin_comment: str = '',
    ):
        if request_obj.status != UserProfileChangeRequest.STATUS_PENDING:
            raise ValueError(ProfileChangeRequestService.ALREADY_REVIEWED_MESSAGE)

        request_obj.status = UserProfileChangeRequest.STATUS_REJECTED
        request_obj.admin_comment = (admin_comment or '').strip()
        request_obj.reviewed_by = reviewer
        request_obj.reviewed_at = timezone.now()
        request_obj.save(update_fields=['status', 'admin_comment', 'reviewed_by', 'reviewed_at'])
        return request_obj
