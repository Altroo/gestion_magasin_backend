from django.db import migrations


RELEASE = {"date": "2026-12-02", "version": "2.10.13"}


def record_release(apps, schema_editor):
    apps.get_model("ws", "ChangelogEntry").objects.using(
        schema_editor.connection.alias
    ).get_or_create(
        **RELEASE,
        defaults={
            "title_fr": "Badges caissiers",
            "title_en": "Cashier badges",
            "changes_fr": (
                "Imprimez un badge au format carte avec le nom complet du caissier "
                "et son code-barres depuis la liste des caissiers.\n"
                "Scannez le badge à la caisse pour valider une vente. Le code de "
                "vente à quatre chiffres reste disponible."
            ),
            "changes_en": (
                "Print a card-sized badge with the cashier’s full name and barcode "
                "from the cashier list.\n"
                "Scan the badge at checkout to confirm a sale. Cashiers can still "
                "enter their four-digit sales code."
            ),
            "is_published": False,
        },
    )


def remove_release(apps, schema_editor):
    apps.get_model("ws", "ChangelogEntry").objects.using(
        schema_editor.connection.alias
    ).filter(**RELEASE).delete()


class Migration(migrations.Migration):
    dependencies = [
        ("accounts", "0010_sellersalecode_badge_hash"),
        ("ws", "0016_stock_import_release"),
    ]
    operations = [migrations.RunPython(record_release, remove_release)]
