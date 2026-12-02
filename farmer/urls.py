from django.urls import path
from . import views

urlpatterns = [
    path("", views.index, name="index"),
    path("traylist", views.traylist, name="traylist"),
    path("plants", views.plants, name="plants"),
    path("medium", views.medium, name="medium"),
    path("harvest", views.harvest, name="harvest"),
    path("history", views.history, name="history"),
    path("harvest/<int:pk>/loose-discard", views.close_loose_crop, name="close_loose_crop"),
    path("report", views.report, name="report"),
]