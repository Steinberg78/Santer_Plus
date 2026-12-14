from django.urls import path

from . import views

app_name = "clinical"

urlpatterns = [
    path("", views.search, name="search"),
    path("acces-rapide/", views.quick_search, name="quick_search"),
    path("nouveau/", views.create, name="create"),
    path("activite/", views.activity, name="activity"),
    path("<str:identifiant>/", views.detail, name="detail"),
    path("<str:identifiant>/acces/", views.access, name="access"),
    path("<str:identifiant>/identite/", views.identity_edit, name="identity_edit"),
    path("<str:identifiant>/antecedents/nouveau/", views.antecedent_create, name="antecedent_create"),
    path("<str:identifiant>/consultations/nouvelle/", views.consultation_create, name="consultation_create"),
    path("<str:identifiant>/examens/nouveau/", views.examen_create, name="examen_create"),
    path("<str:identifiant>/prescriptions/nouvelle/", views.prescription_create, name="prescription_create"),
    path("<str:identifiant>/hospitalisations/nouvelle/", views.hospitalisation_create, name="hospitalisation_create"),
    path("<str:identifiant>/soins/nouveau/", views.soin_create, name="soin_create"),
    path("consultations/<int:pk>/", views.consultation_detail, name="consultation_detail"),
    path("consultations/<int:pk>/modifier/", views.consultation_edit, name="consultation_edit"),
    path("examens/<int:pk>/resultat/", views.examen_result, name="examen_result"),
    path("prescriptions/<int:pk>/suivi/", views.prescription_status, name="prescription_status"),
    path("hospitalisations/<int:pk>/sortie/", views.hospitalisation_discharge, name="hospitalisation_discharge"),
]
