"""Run tray regression tests against an isolated in-memory database."""
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "Capstone.settings")
from django.conf import settings

if "--postgres" in sys.argv:
    # Django creates and destroys only this separate test database.
    settings.DATABASES["default"]["TEST"] = {"NAME": "test_farmer_duplicate_fixes"}
else:
    settings.DATABASES = {"default": {"ENGINE": "django.db.backends.sqlite3", "NAME": ":memory:"}}
import django

django.setup()
from django.core.management import call_command

call_command("makemigrations", check=True, dry_run=True, verbosity=1)
labels = ["farmer.test_tray_writes"]
if "--postgres" in sys.argv:
    labels.append("farmer.tests")
call_command("test", *labels, verbosity=1, interactive=False)
