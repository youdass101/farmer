from django.db import migrations, models


def preserve_existing_numbers(apps, schema_editor):
    """Grandfather duplicates without changing any existing identity or relation."""
    Tray = apps.get_model("farmer", "Tray")
    Plant = apps.get_model("farmer", "Plant")
    alias = schema_editor.connection.alias
    groups = Tray.objects.using(alias).values("name_id", "number").annotate(
        count=models.Count("pk"), first=models.Min("pk"),
    ).filter(count__gt=1)
    for group in groups.iterator():
        Tray.objects.using(alias).filter(
            name_id=group["name_id"], number=group["number"],
        ).exclude(pk=group["first"]).update(legacy_number=True)
    maxima = Tray.objects.using(alias).values("name_id").annotate(last=models.Max("number"))
    for group in maxima.iterator():
        Plant.objects.using(alias).filter(pk=group["name_id"]).update(
            last_tray_number=max(0, group["last"]),
        )


class Migration(migrations.Migration):
    dependencies = [("farmer", "0028_bulk_tray_waste")]

    operations = [
        migrations.AddField(
            model_name="plant", name="last_tray_number",
            field=models.PositiveBigIntegerField(default=0, editable=False),
        ),
        migrations.AddField(
            model_name="tray", name="legacy_number",
            field=models.BooleanField(default=False, editable=False),
        ),
        migrations.RunPython(preserve_existing_numbers, migrations.RunPython.noop),
        migrations.AddConstraint(
            model_name="tray",
            constraint=models.UniqueConstraint(
                fields=("name", "number"), condition=models.Q(legacy_number=False),
                name="unique_current_tray_number",
            ),
        ),
    ]
