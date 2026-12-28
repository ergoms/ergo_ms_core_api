from django.test import SimpleTestCase
from rest_framework.exceptions import ValidationError

from src.core.cms.adp.models import Role
from src.core.cms.adp.serializers import RoleSerializer


class RoleSerializerTests(SimpleTestCase):
    def setUp(self):
        self.role = Role(name='Пользователь', is_system=True)

    def test_returning_computed_type_does_not_change_system_status(self):
        serializer = RoleSerializer(
            self.role, data={'description': 'Описание', 'role_type': self.role.role_type}, partial=True,
        )
        self.assertTrue(serializer.is_valid(), serializer.errors)
        self.assertEqual(serializer.validated_data, {'description': 'Описание'})

    def test_system_status_cannot_be_removed(self):
        for value in (False, 'false', 0):
            with self.subTest(value=value):
                serializer = RoleSerializer(self.role, data={'is_system': value}, partial=True)
                self.assertFalse(serializer.is_valid())
                self.assertIn('is_system', serializer.errors)

    def test_builtin_name_is_part_of_role_type(self):
        serializer = RoleSerializer(self.role, data={}, partial=True)
        with self.assertRaises(ValidationError) as error:
            serializer.validate({'name': 'Другое имя'})
        self.assertIn('name', error.exception.detail)
        self.assertEqual(serializer.validate({'name': self.role.name}), {'name': self.role.name})

    def test_custom_role_can_be_renamed(self):
        role = Role(name='Редактор', is_system=False)
        serializer = RoleSerializer(role, data={}, partial=True)
        self.assertEqual(serializer.validate({'name': 'Автор'}), {'name': 'Автор'})
