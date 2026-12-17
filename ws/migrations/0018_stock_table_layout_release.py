from django.db import migrations


RELEASE = {"date": "2026-12-17", "version": "2.10.15"}


def record_release(apps, schema_editor):
    apps.get_model("ws", "ChangelogEntry").objects.using(
        schema_editor.connection.alias
    ).get_or_create(
        **RELEASE,
        defaults={
            "title_fr": "Présentation des tableaux de stock",
            "title_en": "Stock table layout",
            "changes_fr": (
                "Les tableaux des pages Stock et Transferts stock occupent la même "
                "largeur, avec un séparateur entre les demandes et la liste principale.\n"
                "Le titre des demandes figure dans la barre d’outils. Sur mobile, "
                "l’icône et le champ de recherche restent dans cette barre."
            ),
            "changes_en": (
                "Tables on the Stock and Stock Transfers pages share the same width, "
                "with a divider between requests and the main list.\n"
                "The request title sits in the toolbar. On mobile, the search icon "
                "and input stay within the toolbar."
            ),
            "is_published": False,
        },
    )


def remove_release(apps, schema_editor):
    apps.get_model("ws", "ChangelogEntry").objects.using(
        schema_editor.connection.alias
    ).filter(**RELEASE).delete()


class Migration(migrations.Migration):
    dependencies = [("ws", "0017_cashier_badge_release")]
    operations = [migrations.RunPython(record_release, remove_release)]
