from django.urls import include, path

handler403 = "apps.core.views.error_403"
handler404 = "apps.core.views.error_404"
handler500 = "apps.core.views.error_500"

urlpatterns = [
    path("", include("apps.core.urls")),
    path("compte/", include("apps.accounts.urls")),
    path("patients/", include("apps.clinical.urls")),
    path("facturation/", include("apps.billing.urls")),
    path("audit/", include("apps.audit.urls")),
    path("continuite/", include("apps.continuity.urls")),
    path("rapports/", include("apps.reports.urls")),
]
