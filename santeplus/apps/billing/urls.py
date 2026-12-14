from django.urls import path

from . import views

app_name = "billing"

urlpatterns = [
    path("", views.invoice_list, name="list"),
    path("export/", views.invoice_export, name="export"),
    path("nouvelle/", views.invoice_create, name="create"),
    path("<int:pk>/", views.invoice_detail, name="detail"),
    path("<int:pk>/paiement/", views.invoice_pay, name="pay"),
    path("<int:pk>/annulation/", views.invoice_cancel, name="cancel"),
    path("<int:pk>/impression/", views.invoice_print, name="print"),
]
