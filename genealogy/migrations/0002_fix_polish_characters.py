from django.db import migrations


def forwards(apps, schema_editor):
    from genealogy.repair import repair
    repair(apps.get_model)


class Migration(migrations.Migration):
    dependencies = [('genealogy', '0001_initial')]
    operations = [migrations.RunPython(forwards, migrations.RunPython.noop)]
