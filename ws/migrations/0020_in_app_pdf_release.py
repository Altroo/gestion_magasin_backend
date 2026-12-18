from django.db import migrations


def record_release(apps, schema_editor):
    entries = apps.get_model("ws", "ChangelogEntry").objects.using(
        schema_editor.connection.alias
    )
    entries.get_or_create(
        date="2026-12-18",
        version="2.10.17",
        defaults={
            "title_fr": "Aperçu et impression des factures et rapports PDF",
            "title_en": "Invoice and report PDF preview and printing",
            "changes_fr": (
                "Les factures de vente et les rapports PDF s’ouvrent dans la fenêtre active, "
                "depuis le navigateur ou l’application installée.\n"
                "Imprimez ou téléchargez le PDF depuis l’aperçu."
            ),
            "changes_en": (
                "Sales invoices and PDF reports open in the current window in the browser and "
                "the installed app.\n"
                "Print or download the PDF from its preview."
            ),
            "is_published": False,
        },
    )


class Migration(migrations.Migration):
    dependencies = [("ws", "0019_full_width_grids_release")]
    operations = [migrations.RunPython(record_release, migrations.RunPython.noop)]
