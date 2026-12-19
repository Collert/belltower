from django.db import migrations


class Migration(migrations.Migration):
    """Tasks no longer expire and disappear: the time they had becomes their due time."""

    dependencies = [('tasks', '0004_list_admins_task_assignee')]

    operations = [migrations.RenameField(model_name='task', old_name='expires_at', new_name='due_at')]
