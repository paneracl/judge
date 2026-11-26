"""Greek names for the starting tags. Only fills names that are still blank."""

from django.db import migrations

GREEK = {
    "simulation": "Προσομοίωση",
    "if-else": "Δομή επιλογής",
    "loops": "Δομές επανάληψης",
    "arrays": "Πίνακες",
    "2d-arrays": "Δισδιάστατοι πίνακες",
    "functions": "Συναρτήσεις",
    "sorting": "Ταξινόμηση",
    "searching": "Αναζήτηση",
    "structures": "Δομές (struct)",
    "ad-hoc": "Ad-hoc",
}


def add_greek_names(apps, schema_editor):
    Tag = apps.get_model("core", "Tag")
    for slug, name_el in GREEK.items():
        Tag.objects.filter(slug=slug, name_el="").update(name_el=name_el)


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0008_tag_greek_name"),
    ]

    operations = [
        migrations.RunPython(add_greek_names, migrations.RunPython.noop),
    ]
