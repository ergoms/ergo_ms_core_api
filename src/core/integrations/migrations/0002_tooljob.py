import uuid

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('core_integrations', '0001_initial')]
    operations = [
        migrations.CreateModel(
            name='ToolJob',
            fields=[
                ('id', models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ('owner', models.UUIDField()),
                ('module', models.CharField(max_length=128)),
                ('operation', models.CharField(max_length=64)),
                ('version', models.PositiveSmallIntegerField(default=1)),
                ('source', models.UUIDField()),
                ('revision', models.CharField(max_length=128)),
                ('request_id', models.UUIDField()),
                ('queue', models.CharField(max_length=128)),
                ('node', models.CharField(blank=True, max_length=255)),
                ('state', models.CharField(default='queued', max_length=16)),
                ('reason', models.CharField(blank=True, max_length=48)),
                ('deadline', models.DateTimeField(db_index=True)),
                ('result', models.JSONField(default=dict)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
            ],
            options={
                'db_table': 'core_tool_job',
                'constraints': [
                    models.UniqueConstraint(fields=('owner', 'module', 'request_id'), name='core_tool_request_unique'),
                ],
            },
        ),
    ]
