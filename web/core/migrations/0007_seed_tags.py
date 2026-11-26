"""Create the starting set of problem tags."""

from django.db import migrations

TAGS = [
    ("simulation", "Simulation"),
    ("if-else", "if...else"),
    ("loops", "Loops"),
    ("arrays", "Arrays"),
    ("2d-arrays", "2D arrays"),
    ("functions", "Functions"),
    ("sorting", "Sorting"),
    ("searching", "Searching"),
    ("structures", "Structures"),
    ("ad-hoc", "Ad-hoc"),
]


def create_tags(apps, schema_editor):
    Tag = apps.get_model("core", "Tag")
    for order, (slug, name) in enumerate(TAGS, start=1):
        Tag.objects.get_or_create(slug=slug, defaults={"name": name, "order": order * 10})


def remove_tags(apps, schema_editor):
    Tag = apps.get_model("core", "Tag")
    Tag.objects.filter(slug__in=[slug for slug, _ in TAGS], problems__isnull=True).delete()


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0006_tags"),
    ]

    operations = [
        migrations.RunPython(create_tags, remove_tags),
    ]
