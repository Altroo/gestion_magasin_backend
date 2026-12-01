from django.db import migrations


def record_release(apps, schema_editor):
    apps.get_model("ws", "ChangelogEntry").objects.using(
        schema_editor.connection.alias
    ).get_or_create(
        date="2026-12-01",
        version="2.10.10",
        defaults={
            "title_fr": "Gestion des caissiers pour les administrateurs",
            "title_en": "Cashier management for administrators",
            "changes_fr": "Les administrateurs peuvent ajouter des caissiers et leur envoyer des codes de vente depuis la page Caissiers, avec leur propre compte.",
            "changes_en": "Administrators can add cashiers and email their sales codes from the Cashiers page using their own account.",
            "is_published": False,
        },
    )


def remove_release(apps, schema_editor):
    apps.get_model("ws", "ChangelogEntry").objects.using(
        schema_editor.connection.alias
    ).filter(date="2026-12-01", version="2.10.10").delete()


class Migration(migrations.Migration):
    dependencies = [("ws", "0013_cashier_send_code_release")]
    operations = [migrations.RunPython(record_release, remove_release)]
