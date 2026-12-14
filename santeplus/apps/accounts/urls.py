from django.urls import path

from . import views

app_name = "accounts"

urlpatterns = [
    path("connexion/", views.login_view, name="login"),
    path("connexion/verification/", views.totp_view, name="totp"),
    path("deconnexion/", views.logout_view, name="logout"),
    path("mot-de-passe/", views.password_change_view, name="password_change"),
    path("securite/", views.security_view, name="security"),
    path("utilisateurs/", views.user_list, name="user_list"),
    path("utilisateurs/nouveau/", views.user_create, name="user_create"),
    path("utilisateurs/<int:pk>/", views.user_detail, name="user_detail"),
    path("utilisateurs/<int:pk>/modifier/", views.user_edit, name="user_edit"),
    path("utilisateurs/<int:pk>/activation/", views.user_toggle_active, name="user_toggle_active"),
    path("utilisateurs/<int:pk>/reinitialiser/", views.user_reset_password, name="user_reset_password"),
    path("utilisateurs/<int:pk>/deverrouiller/", views.user_unlock, name="user_unlock"),
    path("roles/", views.roles_view, name="roles"),
    path("roles/tests-sql/", views.sql_privilege_test, name="sql_tests"),
    path("sites/", views.sites_view, name="sites"),
    path("referentiels/<slug:kind>/nouveau/", views.referential_edit, name="referential_create"),
    path("referentiels/<slug:kind>/<int:pk>/", views.referential_edit, name="referential_edit"),
]
