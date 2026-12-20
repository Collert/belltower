from django.db import migrations

# One entry per sixteenth note: the grid row that sounds (0 = C6 … 7 = C5), -1 = silence.
JINGLES = [
    ('Bell Tower chime', [0, -1, 3, -1, 5, -1, 7, -1, -1, -1, -1, -1, -1, -1, -1, -1]),
    ('Gentle', [7, -1, -1, 5, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1]),
    ('Urgent', [0, -1, 0, -1, 0, -1, -1, -1, 0, -1, 0, -1, 0, -1, -1, -1]),
    ('Triple beep', [3, -1, 3, -1, 3, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1]),
    ('Order up', [7, -1, 5, -1, 3, -1, 0, 0, -1, -1, 0, -1, -1, -1, -1, -1]),
]


def add_jingles(apps, schema_editor):
    Jingle = apps.get_model('pagers', 'Jingle')
    for i, (name, steps) in enumerate(JINGLES):
        Jingle.objects.create(name=name, steps=steps, bpm=132, is_default=i == 0)


class Migration(migrations.Migration):
    dependencies = [('pagers', '0001_belltower_0_1')]

    operations = [migrations.RunPython(add_jingles, migrations.RunPython.noop)]
