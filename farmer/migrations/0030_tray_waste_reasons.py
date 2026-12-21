"""Add waste metadata/analytics indexes without rewriting original production data.

Runs after 0029. Defaults preserve unknown historical reasons/coverage; only
existing positive wasted_trays links justify marking a batch's coverage known.
Model definitions mirror farmer/models.py; use historical apps in the data step.
"""
from django.db import migrations, models


def mark_known_waste(apps, schema_editor):
    """Take Django's historical app registry/schema editor; return no value.

    Updates only waste_recorded on the migration's database alias for batches
    with existing waste links. Does not change tray identities, inputs or yield.
    Called by RunPython below; reversing the schema drops the added metadata,
    so no reconstruction of unknown historical values is attempted.
    """
    BulkHarvest = apps.get_model("farmer", "BulkHarvest")
    BulkHarvest.objects.using(schema_editor.connection.alias).filter(
        wasted_trays__isnull=False,
    ).update(waste_recorded=True)


class Migration(migrations.Migration):
    dependencies = [("farmer", "0029_safe_tray_numbers")]

    operations = [
        # Create the metadata before inspecting links; add indexes after the
        # data step to support the event-date filters in analytics.py.
        migrations.AddField(model_name="bulkharvest", name="waste_recorded", field=models.BooleanField(default=False, editable=False)),
        migrations.AddField(
            model_name="tray", name="waste_reason",
            field=models.CharField(max_length=20, default="unknown", choices=[
                ("mold", "Mold or fungal contamination"), ("germination", "Poor germination"),
                ("growth", "Poor growing performance"), ("quality", "Poor harvest quality"),
                ("overproduction", "Overproduction"), ("pest", "Pest damage"),
                ("other", "Other"), ("unknown", "Unknown"),
            ]),
        ),
        migrations.AddField(model_name="tray", name="waste_notes", field=models.TextField(blank=True)),
        migrations.RunPython(mark_known_waste, migrations.RunPython.noop),
        migrations.AddIndex(model_name="tray", index=models.Index(fields=["start"], name="tray_start_analytics")),
        migrations.AddIndex(model_name="tray", index=models.Index(fields=["wasted_on"], name="tray_waste_date_analytics")),
        migrations.AddIndex(model_name="bulkharvest", index=models.Index(fields=["Harvestdate"], name="bulk_date_analytics")),
        migrations.AddIndex(model_name="harvest", index=models.Index(fields=["date"], name="harvest_date_analytics")),
    ]
