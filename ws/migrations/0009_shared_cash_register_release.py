import django.utils.timezone
from django.db import migrations, models


def record_release(apps, schema_editor):
    apps.get_model("ws", "ChangelogEntry").objects.using(
        schema_editor.connection.alias
    ).get_or_create(
        date="2026-12-01",
        version="2.10.5",
        defaults={
            "title_fr": "Compte Caisse partagé et codes de vente",
            "title_en": "Shared Caisse account and seller codes",
            "changes_fr": (
                "Le compte Caisse partagé reste connecté pour les ventes.\n"
                "Chaque vendeur choisit son code de vente à 4 chiffres depuis son compte personnel.\n"
                "En caisse, sélectionnez le vendeur et saisissez son code pour lui attribuer la vente."
            ),
            "changes_en": (
                "The shared Caisse account stays signed in for checkout.\n"
                "Each seller sets their own four-digit code from their personal account.\n"
                "At checkout, select the seller and enter their code to record the sale under their name."
            ),
            "is_published": False,
        },
    )


def remove_release(apps, schema_editor):
    apps.get_model("ws", "ChangelogEntry").objects.using(
        schema_editor.connection.alias
    ).filter(date="2026-12-01", version="2.10.5").delete()


class Migration(migrations.Migration):
    dependencies = [("ws", "0008_checkout_seller_confirmation_release")]
    operations = [
        migrations.AlterField(
            model_name="changelogentry",
            name="date",
            field=models.DateField(default=django.utils.timezone.localdate),
        ),
        migrations.AddConstraint(
            model_name="changelogentry",
            constraint=models.UniqueConstraint(fields=("date", "version"), name="unique_changelog_release_per_day"),
        ),
        migrations.RunPython(record_release, remove_release),
    ]
