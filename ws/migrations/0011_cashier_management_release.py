from django.db import migrations


def record_release(apps, schema_editor):
    apps.get_model("ws", "ChangelogEntry").objects.using(
        schema_editor.connection.alias
    ).get_or_create(
        date="2026-12-01",
        version="2.10.7",
        defaults={
            "title_fr": "Liste des caissiers et code de vente",
            "title_en": "Cashier list and checkout codes",
            "changes_fr": (
                "Ajoutez un caissier depuis la page Caissiers avec son nom et son e-mail. Un code unique à quatre chiffres lui est envoyé.\n"
                "Le compte Caisse reste connecté. À chaque vente, le code du caissier suffit pour enregistrer la vente à son nom."
            ),
            "changes_en": (
                "Add a cashier from the Cashiers page using their name and email. They receive a unique four-digit code by email.\n"
                "The shared Caisse account stays signed in. At each checkout, the cashier enters their code to record the sale in their name."
            ),
            "is_published": False,
        },
    )


def remove_release(apps, schema_editor):
    apps.get_model("ws", "ChangelogEntry").objects.using(
        schema_editor.connection.alias
    ).filter(date="2026-12-01", version="2.10.7").delete()


class Migration(migrations.Migration):
    dependencies = [("ws", "0010_seller_code_setup_message_release")]
    operations = [migrations.RunPython(record_release, remove_release)]
