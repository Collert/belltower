from django.db import migrations

TEMPLATES = [
    ('Event planning', ['Two weeks out', 'This week', 'Day of']),
    ('Before, during, after', ['Before', 'During', 'After']),
]


def add_templates(apps, schema_editor):
    SectionTemplate = apps.get_model('tasks', 'SectionTemplate')
    for position, (name, sections) in enumerate(TEMPLATES):
        SectionTemplate.objects.create(name=name, sections=sections, position=position)


class Migration(migrations.Migration):
    dependencies = [('tasks', '0006_belltower_0_1')]

    operations = [migrations.RunPython(add_templates, migrations.RunPython.noop)]
