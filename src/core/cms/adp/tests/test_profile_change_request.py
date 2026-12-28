from types import SimpleNamespace
from unittest.mock import patch

from django.test import SimpleTestCase

from src.core.cms.adp.profile_change_serializers import UserProfileChangeRequestSerializer
from src.core.cms.adp.services.profile_change_request import (
    ProfileChangeRequestService as Service,
    RegistrationService,
    UserProfileChangeRequest,
)


class ProfileChangeRequestTests(SimpleTestCase):
    def setUp(self):
        self.user = SimpleNamespace(pk=7, email='  User@Example.org ', first_name=' Анна ', last_name='Иванова')
        self.data = dict(email='user@example.org', first_name='Анна', last_name=' Иванова ', middle_name=None, phone='')

    def test_identical_after_normalization_is_not_a_change(self):
        self.assertFalse(Service.profile_data_differs(self.user, **self.data))
        with (
            patch.object(Service, 'is_request_flow_enabled', return_value=True),
            patch.object(RegistrationService, 'validate_email_uniqueness', return_value=None),
            self.assertRaisesMessage(ValueError, str(Service.NO_CHANGES_MESSAGE)),
        ):
            Service.create_request(self.user, **self.data)

    def test_saved_fields_and_display_match_comparison(self):
        self.user.adp_profile = SimpleNamespace(phone='1234567')
        self.assertTrue(Service.profile_data_differs(self.user, **self.data))
        with (
            patch.object(Service, 'is_request_flow_enabled', return_value=True),
            patch.object(RegistrationService, 'validate_email_uniqueness', return_value=None),
            patch.object(Service, 'has_pending_request', return_value=False),
            patch.object(UserProfileChangeRequest.objects, 'create', side_effect=SimpleNamespace) as create,
        ):
            request = Service.create_request(self.user, comment=' ok ', **self.data)
        create.assert_called_once_with(
            user=self.user, email='user@example.org', first_name='Анна', last_name='Иванова',
            middle_name='', phone='', comment='ok',
        )
        self.assertEqual(UserProfileChangeRequestSerializer().get_requested_full_name(request), 'Иванова Анна')
