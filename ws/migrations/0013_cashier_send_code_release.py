from django.db import migrations


def record_release(apps, schema_editor):
    apps.get_model("ws", "ChangelogEntry").objects.using(
        schema_editor.connection.alias
    ).get_or_create(
        date="2026-12-01",
        version="2.10.9",
        defaults={
            "title_fr": "Envoi du code depuis la liste des caissiers",
            "title_en": "Send a code from the cashier list",
            "changes_fr": "Pour un caissier dont le code est à configurer, utilisez l’action Envoyer le code sur sa ligne.",
            "changes_en": "Use the Send code action on the row of a cashier who still needs a sales code.",
            "is_published": False,
        },
    )


def remove_release(apps, schema_editor):
    apps.get_model("ws", "ChangelogEntry").objects.using(
        schema_editor.connection.alias
    ).filter(date="2026-12-01", version="2.10.9").delete()


class Migration(migrations.Migration):
    dependencies = [("ws", "0012_cashier_list_grid_release")]
    operations = [migrations.RunPython(record_release, remove_release)]
