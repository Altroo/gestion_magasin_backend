from django.db import migrations


def record_release(apps, schema_editor):
    apps.get_model("ws", "ChangelogEntry").objects.using(
        schema_editor.connection.alias
    ).get_or_create(
        date="2026-12-01",
        version="2.10.11",
        defaults={
            "title_fr": "Gestion des caissiers réservée aux administrateurs",
            "title_en": "Cashier management for administrators only",
            "changes_fr": (
                "Les administrateurs ajoutent les caissiers et envoient les codes dans Opérations, puis Caissiers.\n"
                "Sur le compte Caisse, le caissier saisit son code à quatre chiffres pour valider chaque vente."
            ),
            "changes_en": (
                "Administrators add cashiers and send codes from Operations, then Cashiers.\n"
                "On the shared Caisse account, each cashier enters their four-digit code to confirm a sale."
            ),
            "is_published": False,
        },
    )


def remove_release(apps, schema_editor):
    apps.get_model("ws", "ChangelogEntry").objects.using(
        schema_editor.connection.alias
    ).filter(date="2026-12-01", version="2.10.11").delete()


class Migration(migrations.Migration):
    dependencies = [("ws", "0014_admin_cashier_management_release")]
    operations = [migrations.RunPython(record_release, remove_release)]
