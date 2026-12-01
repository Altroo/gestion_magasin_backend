from django.db import migrations


def record_release(apps, schema_editor):
    entry, _ = apps.get_model("ws", "ChangelogEntry").objects.using(
        schema_editor.connection.alias
    ).get_or_create(
        date="2026-12-01",
        defaults={
            "version": "2.10.4",
            "title_fr": "Confirmation du vendeur en caisse",
            "title_en": "Seller confirmation at checkout",
            "changes_fr": (
                "Pour valider et imprimer, le vendeur sélectionné saisit son mot de passe Gestion Magasin.\n"
                "Un collègue peut choisir son nom et valider la vente sans changer de session. "
                "La vente et son historique sont attribués au vendeur confirmé.\n"
                "Si la connexion est interrompue, le panier reste disponible pour réessayer."
            ),
            "changes_en": (
                "To confirm and print, the selected seller enters their Gestion Magasin password.\n"
                "A coworker can select their name and confirm the sale without switching sessions. "
                "The sale and its activity history are attributed to the confirmed seller.\n"
                "If the connection drops, the cart stays available for retry."
            ),
            "is_published": False,
        },
    )
    if entry.version != "2.10.4":
        raise ValueError("Another changelog entry already exists for this release date")


class Migration(migrations.Migration):
    dependencies = [("ws", "0007_internal_model_fallback")]
    operations = [migrations.RunPython(record_release, migrations.RunPython.noop)]
