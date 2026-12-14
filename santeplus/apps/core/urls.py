from django.urls import path

from . import views

app_name = "core"

urlpatterns = [
    path("", views.home, name="home"),
    path("tableau-de-bord/", views.dashboard, name="dashboard"),
    path("cliniques/", views.clinics, name="clinics"),
    path("guide/", views.guide, name="guide"),
    path("session/ping/", views.session_ping, name="ping"),
]
