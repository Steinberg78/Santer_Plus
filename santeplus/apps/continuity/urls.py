from django.urls import path

from . import views

app_name = "continuity"

urlpatterns = [
    path("", views.dashboard, name="dashboard"),
    path("tests/<int:pk>/", views.test_detail, name="test_detail"),
    path("synchroniser/", views.sync_now, name="sync"),
    path("coherence/", views.check_consistency, name="consistency"),
    path("reconstruire/", views.rebuild, name="rebuild"),
    path("bascule/<slug:action>/", views.failover_action, name="failover"),
    path("sauvegardes/planification/", views.schedule_update, name="schedule"),
    path("sauvegardes/restauration-date/", views.pitr, name="pitr"),
    path("bac-a-sable/arret/", views.sandbox_stop, name="sandbox_stop"),
    path("sauvegardes/<slug:kind>/", views.backup_now, name="backup"),
    path("sauvegardes/<int:pk>/verifier/", views.backup_verify, name="backup_verify"),
    path("sauvegardes/<int:pk>/restauration-test/", views.backup_restore_test, name="backup_restore"),
]
