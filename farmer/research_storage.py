"""Private attachment storage for JournalImage and authenticated research views."""
from pathlib import Path
import os
from django.conf import settings
from django.core.files.storage import FileSystemStorage
from django.utils.deconstruct import deconstructible


@deconstructible
class ResearchImageStorage(FileSystemStorage):
    """Store outside public MEDIA_ROOT; only the login-protected image route reads it."""
    def __init__(self):
        """Take no arguments; read the private root setting without writing files."""
        super().__init__()

    @property
    def base_location(self):
        """Resolve the private root dynamically so isolated tests can override it."""
        return str(getattr(settings, "RESEARCH_IMAGE_ROOT", Path(settings.BASE_DIR) / "private_research_media"))

    @property
    def location(self):
        """Return an absolute storage root; user input never selects directories."""
        return os.path.abspath(self.base_location)

    def url(self, name):
        """Reject public URLs; research_views.image serves authorized file responses."""
        raise ValueError("Research images require the authenticated image endpoint.")
