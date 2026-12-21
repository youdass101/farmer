from django.urls import path
from . import views
from . import analytics_views
from . import research_views

urlpatterns = [
    # R&D identities are separate from commercial trays. Every view requires login;
    # write routes validate CSRF POSTs and photo routes never expose public media URLs.
    path("research", research_views.dashboard, name="research"),
    path("research/experiments/new", research_views.experiment_form, name="research-experiment-new"),
    path("research/experiments/<int:pk>", research_views.experiment_detail, name="research-experiment"),
    path("research/experiments/<int:pk>/edit", research_views.experiment_form, name="research-experiment-edit"),
    path("research/experiments/<int:pk>/complete", research_views.experiment_complete, name="research-experiment-complete"),
    path("research/experiments/<int:pk>/results", research_views.experiment_results, name="research-experiment-results"),
    path("research/experiments/<int:pk>/compare", research_views.comparison, name="research-compare"),
    path("research/trays/new", research_views.tray_create, name="research-tray-new"),
    path("research/trays/<int:pk>", research_views.tray_detail, name="research-tray"),
    path("research/trays/<int:pk>/complete", research_views.tray_complete, name="research-tray-complete"),
    path("research/trays/<int:tray_pk>/journal/new", research_views.journal_form, name="research-entry-new"),
    path("research/trays/<int:tray_pk>/journal/<int:pk>/edit", research_views.journal_form, name="research-entry-edit"),
    path("research/journal/<int:pk>/delete", research_views.journal_delete, name="research-entry-delete"),
    path("research/images/<int:pk>", research_views.image, name="research-image"),
    path("research/images/<int:pk>/thumbnail", research_views.image, {"thumbnail": True}, name="research-thumbnail"),
    path("research/images/<int:pk>/edit", research_views.image_edit, name="research-image-edit"),
    path("research/images/<int:pk>/delete", research_views.image_delete, name="research-image-delete"),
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
