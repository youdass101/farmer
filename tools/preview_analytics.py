"""Serve synthetic analytics on localhost, using a separate SQLite preview database.

Never import this setup into production settings. Optional SCSS compilation writes
only .test-artifacts/analytics-preview.css; tracked CSS/SCSS entry points stay intact.
"""
import os
import sys
import types
from datetime import datetime, timedelta
from pathlib import Path
from wsgiref.simple_server import make_server

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "Capstone.settings")
from django.conf import settings

ARTIFACTS = ROOT / ".test-artifacts"
ARTIFACTS.mkdir(exist_ok=True)
PREVIEW_PORT = int(sys.argv[1]) if len(sys.argv) > 1 else 8765
# Each preview port has its own disposable database and private attachment root.
# In particular, browser photo tests must never write into the application's
# normal RESEARCH_IMAGE_ROOT, even though their SQL database is already isolated.
settings.DATABASES = {"default": {"ENGINE": "django.db.backends.sqlite3", "NAME": str(ARTIFACTS / f"analytics-preview-{PREVIEW_PORT}.sqlite3")}}
settings.RESEARCH_IMAGE_ROOT = ARTIFACTS / f"private-research-preview-{PREVIEW_PORT}"
settings.ALLOWED_HOSTS = ["127.0.0.1", "localhost"]


class PreviewUserMiddleware:
    """Authenticate only the synthetic localhost preview, never the farm app."""
    def __init__(self, get_response):
        """Take Django's next request handler and store it; no records are touched."""
        self.get_response = get_response

    def __call__(self, request):
        """Take a preview HttpRequest; return the next handler's HttpResponse.

        Reads the synthetic user from the preview SQLite database and assigns
        request.user. Registered only by main(), never by production settings.
        """
        from farmer.models import User
        request.user = User.objects.get(username="synthetic-preview")
        return self.get_response(request)


def main():
    """Take optional CLI port (default 8765) and run a localhost preview server.

    Creates/migrates only .test-artifacts/analytics-preview-PORT.sqlite3, seeds demo
    records once, and compiles SCSS into analytics-preview.css. Connects the real
    app routes/templates to this isolated DB and preview-only authentication.
    Blocks until the server stops; produces preview files and HTTP responses,
    uses a per-port private photo root, and never reads/writes the farm DB or
    changes tracked CSS. Requires Django and
    either sass-embedded or an already generated preview stylesheet.
    """
    settings.MIDDLEWARE = [*settings.MIDDLEWARE, "__main__.PreviewUserMiddleware"]
    import django
    django.setup()
    from django.core.management import call_command
    from django.core.wsgi import get_wsgi_application
    from django.http import HttpResponse
    from django.urls import include, path
    from django.views.static import serve
    from farmer.analytics import BEIRUT
    from farmer.models import Medium, Plant, Tray, User
    from farmer.dfunctions.bulkharvest import create_bulk_harvest

    call_command("migrate", verbosity=0, interactive=False)
    user, created = User.objects.get_or_create(username="synthetic-preview")
    if created:
        medium = Medium.objects.create(name="Preview coco", coco=100, soil=0)
        for index, name in enumerate(["Rambo radish", "Pea shoots", "Broccoli"]):
            crop = Plant.objects.create(name=name, seeds=23 + index * 5, medium_weight=3000,
                                        pressure=1, blackout=1, harvest=9, packweight=50)
            for day in [2, 7, 12, 17]:
                started = datetime(2026, 12, day, tzinfo=BEIRUT) - timedelta(days=9)
                trays = [Tray.objects.create(name=crop, medium=medium, start=started,
                                              seeds_weight=crop.seeds, medium_weight=3000) for _ in range(10)]
                data = {"id": str([tray.pk for tray in trays]), "Trays": 10, "wasted_trays": index + 1,
                        "PacksQtt": 20 - index * 2, "MixWeight": 50, "waste_reason": ["mold", "growth", "unknown"][index],
                        "waste_notes": "Synthetic preview data", "Harvestdate_year": 2026,
                        "Harvestdate_month": 12, "Harvestdate_day": day}
                create_bulk_harvest(data)
            for _ in range(4):
                Tray.objects.create(name=crop, medium=medium, start=datetime(2026, 12, 15, tzinfo=BEIRUT),
                                    seeds_weight=crop.seeds, medium_weight=3000)
    compiled = ARTIFACTS / "analytics-preview.css"
    try:
        from sass_embedded import compile_file
        result = compile_file(ROOT / "style.scss", compiled, no_sourcemap=True)
        if not result.ok:
            raise RuntimeError(result.error)
    except ImportError:
        if not compiled.exists():
            raise RuntimeError("Install sass-embedded to compile isolated preview styles.")

    def preview_styles(request):
        """Take an HttpRequest and return the compiled preview file as CSS.

        This temporary URL shadows the normal stylesheet only in the synthetic
        server; the project's actual static/Capstone/style.css stays unchanged.
        """
        return HttpResponse(compiled.read_text(encoding="utf-8"), content_type="text/css")

    urls = types.ModuleType("analytics_preview_urls")
    urls.urlpatterns = [path("static/Capstone/style.css", preview_styles),
                        path("static/<path:path>", serve, {"document_root": ROOT / "static"}),
                        path("", include("Capstone.urls"))]
    sys.modules[urls.__name__] = urls
    settings.ROOT_URLCONF = urls.__name__
    port = PREVIEW_PORT
    print(f"Synthetic analytics preview: http://127.0.0.1:{port}/waste?period=custom&start=2026-12-01&end=2026-12-21", flush=True)
    with make_server("127.0.0.1", port, get_wsgi_application()) as server:
        server.serve_forever()


if __name__ == "__main__":
    main()
