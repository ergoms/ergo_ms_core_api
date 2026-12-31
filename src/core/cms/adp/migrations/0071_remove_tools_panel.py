"""Убираем только запись старой панели и её размещения в меню."""

from importlib import import_module

from django.db import migrations


menu = import_module("src.core.cms.adp.migrations.0070_tools_panel_menu")


class Migration(migrations.Migration):
    dependencies = [("cms_adp", "0070_tools_panel_menu")]
    operations = [migrations.RunPython(menu.reverse_tools_menu, menu.populate_tools_menu)]
