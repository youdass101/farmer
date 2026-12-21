from django.urls import path
from . import views
from . import analytics_views

urlpatterns = [
    # Read-only endpoints: analytics_views validates GET filters, calls the
    # shared analytics service, then renders waste.html or production.html.
    path("waste", analytics_views.waste, name="waste"),
    path("analytics", analytics_views.analytics, name="analytics"),
    path("", views.index, name="index"),
    path("traylist", views.traylist, name="traylist"),
    path("plants", views.plants, name="plants"),
    path("medium", views.medium, name="medium"),
    path("harvest", views.harvest, name="harvest"),
    path("history", views.history, name="history"),
    path("report", views.report, name="report"),
]
