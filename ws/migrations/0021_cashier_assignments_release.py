from django.db import migrations


def record_release(apps, schema_editor):
    entries = apps.get_model("ws", "ChangelogEntry").objects.using(
        schema_editor.connection.alias
    )
    entries.get_or_create(
        date="2026-12-19",
        version="2.10.18",
        defaults={
            "title_fr": "Affectations et badges des caissiers",
            "title_en": "Cashier assignments and badges",
            "changes_fr": (
                "Affectez un caissier à plusieurs magasins avec la même adresse e-mail. "
                "Le retrait d’un magasin conserve les ventes au nom du caissier.\n"
                "Imprimez les badges des caissiers depuis Opérations. De nouvelles pages "
                "de suivi sont disponibles dans le panneau d’administration."
            ),
            "changes_en": (
                "Assign a cashier to multiple stores with the same email address. "
                "Removing a store assignment preserves the cashier’s name on past sales.\n"
                "Print cashier badges from Operations. The admin panel includes additional "
                "monitoring pages."
            ),
            "is_published": False,
        },
    )


class Migration(migrations.Migration):
    dependencies = [("ws", "0020_in_app_pdf_release")]
    operations = [migrations.RunPython(record_release, migrations.RunPython.noop)]
