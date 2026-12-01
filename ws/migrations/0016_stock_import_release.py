from django.db import migrations


def record_release(apps, schema_editor):
    apps.get_model("ws", "ChangelogEntry").objects.using(
        schema_editor.connection.alias
    ).get_or_create(
        date="2026-12-01",
        version="2.10.12",
        defaults={
            "title_fr": "Importation du stock de MBR SOUTH",
            "title_en": "MBR SOUTH stock import",
            "changes_fr": (
                "Importez les entrées de stock depuis un fichier Excel ou CSV. Le guide d’importation et ses modèles sont disponibles par e-mail depuis la page Stock.\n"
                "Les tableaux Stock et Demandes d’ajout de stock ont la même largeur."
            ),
            "changes_en": (
                "Import incoming stock from an Excel or CSV file. Get the import guide and both templates by email from the Stock page.\n"
                "The Stock and stock-request tables now use the same width."
            ),
            "is_published": False,
        },
    )


def remove_release(apps, schema_editor):
    apps.get_model("ws", "ChangelogEntry").objects.using(
        schema_editor.connection.alias
    ).filter(date="2026-12-01", version="2.10.12").delete()


class Migration(migrations.Migration):
    dependencies = [("ws", "0015_admin_only_cashiers_release")]
    operations = [migrations.RunPython(record_release, remove_release)]
