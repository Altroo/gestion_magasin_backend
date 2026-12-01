from django.db import migrations


def record_release(apps, schema_editor):
    apps.get_model("ws", "ChangelogEntry").objects.using(
        schema_editor.connection.alias
    ).get_or_create(
        date="2026-12-01",
        version="2.10.6",
        defaults={
            "title_fr": "Configuration du code de vente simplifiée",
            "title_en": "Simpler seller code setup",
            "changes_fr": (
                "La configuration du code s’ouvre à la connexion pour les vendeurs qui n’en ont pas encore.\n"
                "La page Caisse personnelle indique l’état du code. Le code se modifie dans les paramètres de mot de passe."
            ),
            "changes_en": (
                "Sellers without a code see the setup dialog when they sign in.\n"
                "The personal Caisse page shows code status. Sellers can change their code in password settings."
            ),
            "is_published": False,
        },
    )


def remove_release(apps, schema_editor):
    apps.get_model("ws", "ChangelogEntry").objects.using(
        schema_editor.connection.alias
    ).filter(date="2026-12-01", version="2.10.6").delete()


class Migration(migrations.Migration):
    dependencies = [("ws", "0009_shared_cash_register_release")]
    operations = [migrations.RunPython(record_release, remove_release)]
