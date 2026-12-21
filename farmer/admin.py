from django.contrib import admin
from .models import *

# Register your models here.
admin.site.register(User)
admin.site.register(Plant)
admin.site.register(Medium)


@admin.register(Tray)
class TrayAdmin(admin.ModelAdmin):
    # All numbering goes through Tray.save, including product edits in admin.
    readonly_fields = ("number", "fname")


admin.site.register(BulkHarvest)
admin.site.register(Harvest)
