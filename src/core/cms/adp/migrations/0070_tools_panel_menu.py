from django.db import migrations

from src.core.cms.adp.menu.catalog_keys import build_item_catalog_key
from src.core.cms.adp.menu.migration_utils import MenuMigrationHelper


SOURCE = 'core/cms'
ROUTE = 'ToolsPanel'


def populate_tools_menu(apps, schema_editor):
    helper = MenuMigrationHelper(apps, SOURCE)
    parent = helper.MenuItem.objects.filter(module_source=SOURCE, route_name='AdminPanel').first()
    if parent is not None:
        helper.create_route('Инструменты', ROUTE, parent=parent, icon='Wrench', is_admin_only=True)


def reverse_tools_menu(apps, schema_editor):
    key = build_item_catalog_key(SOURCE, route_name=ROUTE)
    for model in ('MenuItem', 'MenuLayoutPlacement'):
        apps.get_model('cms_adp', model).objects.filter(catalog_key=key).delete()


class Migration(migrations.Migration):
    dependencies = [('cms_adp', '0069_userprofile_gender')]
    operations = [migrations.RunPython(populate_tools_menu, reverse_tools_menu)]
