"""Run analytics/app regressions against isolated in-memory SQLite.

Input: optional positional Django test labels; defaults to the farmer app.
Connections: loads Capstone settings, overrides DATABASES before django.setup(),
then runs migration-drift checks and Django's test runner. Output: console test
results and a failing exit on errors. No persistent production/test DB is written.
Example: python -B tools/test_analytics.py farmer.test_waste_analytics
"""
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "Capstone.settings")
from django.conf import settings

# Override before app initialization so even the existing regression tests use
# disposable tables instead of the database configured for normal application use.
settings.DATABASES = {"default": {"ENGINE": "django.db.backends.sqlite3", "NAME": ":memory:"}}
import django

django.setup()
from django.core.management import call_command

call_command("makemigrations", check=True, dry_run=True, verbosity=1)
labels = sys.argv[1:] or ["farmer"]
call_command("test", *labels, verbosity=1, interactive=False)
