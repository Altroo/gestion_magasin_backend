from django.db import migrations


def record_release(apps, schema_editor):
    apps.get_model("ws", "ChangelogEntry").objects.using(
        schema_editor.connection.alias
    ).get_or_create(
        date="2026-12-01",
        version="2.10.8",
        defaults={
            "title_fr": "Tableau des caissiers",
            "title_en": "Cashier table",
            "changes_fr": "La liste des caissiers utilise le tableau de l’application avec recherche, tri, filtres et pagination.",
            "changes_en": "The cashier list uses the app’s standard table with search, sorting, filters, and pagination.",
            "is_published": False,
        },
    )


def remove_release(apps, schema_editor):
    apps.get_model("ws", "ChangelogEntry").objects.using(
        schema_editor.connection.alias
    ).filter(date="2026-12-01", version="2.10.8").delete()


class Migration(migrations.Migration):
    dependencies = [("ws", "0011_cashier_management_release")]
    operations = [migrations.RunPython(record_release, remove_release)]
