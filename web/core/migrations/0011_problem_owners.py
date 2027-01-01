from django.db import migrations


def give_existing_problems_an_owner(apps, schema_editor):
    """Problems from before teachers existed belong to the first administrator."""
    User = apps.get_model("auth", "User")
    first = User.objects.filter(is_superuser=True).order_by("pk").first()
    if first is not None:
        apps.get_model("core", "Problem").objects.filter(owner=None).update(owner=first)


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0010_teachers_and_classes"),
    ]

    operations = [
        migrations.RunPython(give_existing_problems_an_owner, migrations.RunPython.noop),
    ]
