"""Add separate R&D tables; existing production records/IDs are not rewritten.

Foreign keys reuse crop/media catalogs. JournalImage uses private storage rather
than public MEDIA_ROOT; research_services validates/sanitizes all image writes.
"""

import django.core.validators
import django.db.models.deletion
import django.utils.timezone
import farmer.research_storage
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('farmer', '0030_tray_waste_reasons'),
    ]

    operations = [
        migrations.CreateModel(
            name='Experiment',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('name', models.CharField(max_length=200)),
                ('objective', models.CharField(blank=True, max_length=255)),
                ('problem', models.TextField(blank=True)),
                ('expected_outcome', models.TextField(blank=True)),
                ('start_date', models.DateField(db_index=True, default=django.utils.timezone.localdate)),
                ('status', models.CharField(choices=[('planned', 'Planned'), ('active', 'Active'), ('paused', 'Paused'), ('completed', 'Completed')], db_index=True, default='active', max_length=12)),
                ('notes', models.TextField(blank=True)),
                ('conclusion', models.TextField(blank=True)),
                ('outcome', models.CharField(blank=True, choices=[('successful', 'Successful'), ('unsuccessful', 'Unsuccessful'), ('inconclusive', 'Inconclusive')], max_length=16)),
                ('recommended_method', models.TextField(blank=True)),
                ('another_experiment', models.BooleanField(blank=True, null=True)),
                ('completed_on', models.DateField(blank=True, null=True)),
                ('crop', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to='farmer.plant')),
            ],
        ),
        migrations.CreateModel(
            name='JournalEntry',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('observed_at', models.DateTimeField(db_index=True, default=django.utils.timezone.now)),
                ('date_only', models.BooleanField(default=False, editable=False)),
                ('kind', models.CharField(choices=[('seeding', 'Seeding'), ('germination', 'Germination'), ('watering', 'Watering'), ('environment', 'Environmental change'), ('covering', 'Covering or stacking change'), ('lighting', 'Lighting change'), ('problem', 'Problem detected'), ('treatment', 'Treatment or intervention'), ('observation', 'General observation'), ('harvest', 'Harvest'), ('other', 'Other')], default='observation', max_length=16)),
                ('notes', models.TextField(blank=True)),
                ('temperature_c', models.DecimalField(blank=True, decimal_places=2, max_digits=5, null=True, validators=[django.core.validators.MinValueValidator(-50), django.core.validators.MaxValueValidator(100)])),
                ('humidity_percent', models.DecimalField(blank=True, decimal_places=2, max_digits=5, null=True, validators=[django.core.validators.MinValueValidator(0), django.core.validators.MaxValueValidator(100)])),
                ('water_source', models.CharField(blank=True, max_length=255)),
                ('water_ph', models.DecimalField(blank=True, decimal_places=2, max_digits=4, null=True, validators=[django.core.validators.MinValueValidator(0), django.core.validators.MaxValueValidator(14)])),
                ('water_ec', models.DecimalField(blank=True, decimal_places=3, max_digits=8, null=True, validators=[django.core.validators.MinValueValidator(0)])),
                ('water_ml', models.DecimalField(blank=True, decimal_places=2, max_digits=12, null=True, validators=[django.core.validators.MinValueValidator(0)])),
                ('germination_percent', models.DecimalField(blank=True, decimal_places=2, max_digits=5, null=True, validators=[django.core.validators.MinValueValidator(0), django.core.validators.MaxValueValidator(100)])),
                ('light_hours', models.DecimalField(blank=True, decimal_places=2, max_digits=5, null=True, validators=[django.core.validators.MinValueValidator(0), django.core.validators.MaxValueValidator(24)])),
                ('light_intensity', models.DecimalField(blank=True, decimal_places=2, max_digits=12, null=True, validators=[django.core.validators.MinValueValidator(0)])),
                ('light_unit', models.CharField(blank=True, choices=[('lux', 'lux'), ('ppfd', 'µmol/m²/s')], max_length=12)),
                ('covering_method', models.CharField(blank=True, max_length=255)),
                ('applied_weight_kg', models.DecimalField(blank=True, decimal_places=3, max_digits=9, null=True, validators=[django.core.validators.MinValueValidator(0)])),
                ('visible_mold', models.BooleanField(blank=True, null=True)),
                ('pests_present', models.BooleanField(blank=True, null=True)),
                ('plant_health', models.TextField(blank=True)),
                ('created_by', models.ForeignKey(null=True, on_delete=django.db.models.deletion.SET_NULL, to=settings.AUTH_USER_MODEL)),
            ],
            options={
                'ordering': ['observed_at', 'pk'],
            },
        ),
        migrations.CreateModel(
            name='JournalImage',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('image', models.FileField(storage=farmer.research_storage.ResearchImageStorage(), upload_to='')),
                ('thumbnail', models.FileField(storage=farmer.research_storage.ResearchImageStorage(), upload_to='')),
                ('description', models.CharField(blank=True, max_length=300)),
                ('entry', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='images', to='farmer.journalentry')),
            ],
        ),
        migrations.CreateModel(
            name='TestingTray',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('label', models.CharField(blank=True, max_length=120)),
                ('is_control', models.BooleanField(default=False)),
                ('seed_supplier', models.CharField(blank=True, max_length=200)),
                ('seed_lot', models.CharField(blank=True, max_length=120)),
                ('seed_grams', models.DecimalField(blank=True, decimal_places=3, max_digits=10, null=True, validators=[django.core.validators.MinValueValidator(0)])),
                ('medium_ml', models.DecimalField(blank=True, decimal_places=2, max_digits=12, null=True, validators=[django.core.validators.MinValueValidator(0)])),
                ('seeded_on', models.DateField(db_index=True, default=django.utils.timezone.localdate)),
                ('soaking_hours', models.DecimalField(blank=True, decimal_places=2, max_digits=7, null=True, validators=[django.core.validators.MinValueValidator(0)])),
                ('covering_method', models.CharField(blank=True, max_length=255)),
                ('pressure_conditions', models.CharField(blank=True, max_length=255)),
                ('initial_notes', models.TextField(blank=True)),
                ('status', models.CharField(choices=[('growing', 'Growing'), ('harvested', 'Harvested'), ('wasted', 'Wasted')], db_index=True, default='growing', max_length=12)),
                ('completed_on', models.DateField(blank=True, null=True)),
                ('harvest_grams', models.DecimalField(blank=True, decimal_places=3, max_digits=12, null=True, validators=[django.core.validators.MinValueValidator(0)])),
                ('final_germination', models.DecimalField(blank=True, decimal_places=2, max_digits=5, null=True, validators=[django.core.validators.MinValueValidator(0), django.core.validators.MaxValueValidator(100)])),
                ('final_quality', models.CharField(blank=True, max_length=255)),
                ('waste_reason', models.CharField(blank=True, max_length=20)),
                ('final_observations', models.TextField(blank=True)),
                ('crop', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to='farmer.plant')),
                ('experiment', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='trays', to='farmer.experiment')),
                ('medium', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, to='farmer.medium')),
            ],
        ),
        migrations.AddField(
            model_name='journalentry',
            name='tray',
            field=models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='entries', to='farmer.testingtray'),
        ),
    ]
