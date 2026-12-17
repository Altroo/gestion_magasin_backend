from django.db import migrations


RELEASE = {"date": "2026-12-17", "version": "2.10.16"}


def record_release(apps, schema_editor):
    apps.get_model("ws", "ChangelogEntry").objects.using(
        schema_editor.connection.alias
    ).get_or_create(
        **RELEASE,
        defaults={
            "title_fr": "Tableaux en pleine largeur",
            "title_en": "Full-width tables",
            "changes_fr": (
                "Les tableaux de l’application occupent toute la largeur disponible.\n"
                "Sur mobile, la recherche reste dans la barre d’outils et les "
                "colonnes défilent à l’intérieur du tableau."
            ),
            "changes_en": (
                "Tables throughout the app fill the available width.\n"
                "On mobile, search stays in the toolbar and columns scroll "
                "inside the table."
            ),
            "is_published": False,
        },
    )


def remove_release(apps, schema_editor):
    apps.get_model("ws", "ChangelogEntry").objects.using(
        schema_editor.connection.alias
    ).filter(**RELEASE).delete()


class Migration(migrations.Migration):
    dependencies = [("ws", "0018_stock_table_layout_release")]
    operations = [migrations.RunPython(record_release, remove_release)]
