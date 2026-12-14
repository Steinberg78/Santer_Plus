import secrets
import string
from datetime import datetime, timedelta

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import authenticate, login, logout, update_session_auth_hash
from django.contrib.auth.decorators import login_not_required
from django.core.cache import cache
from django.core.paginator import Paginator

from django.db.models import Count, Q
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_http_methods, require_POST

from apps.audit.models import AuditEvent
from apps.audit.services import client_ip, log_event
from apps.billing.models import Prestation
from apps.continuity.cluster import cluster
from apps.core.access import require
from apps.core.db import atomic
from apps.core.middleware import user_agent_fingerprint
from apps.core.models import Site, TypeExamen
from apps.core.roles import ROLE_DESCRIPTIONS, Role, matrix

from . import totp
from .forms import (
    LoginForm, PrestationForm, SecurePasswordChangeForm, SiteForm, TotpForm, TypeExamenForm, UserCreateForm,
    UserUpdateForm,
)
from .models import User

A = AuditEvent.Action
NEUTRAL_ERROR = (
    "Identifiants incorrects ou accès temporairement indisponible. "
    "Vérifiez votre saisie ou contactez l'administrateur de votre site."
)
PENDING_2FA = "sp_pending_2fa"
TEMP_CREDENTIAL = "sp_temp_credential"


def generate_temporary_password(length=14):
    pools = [string.ascii_uppercase, string.ascii_lowercase, string.digits, "!@#$%&*?-_"]
    chars = [secrets.choice(pool) for pool in pools]
    alphabet = "".join(pools)
    chars += [secrets.choice(alphabet) for _ in range(length - len(chars))]
    secrets.SystemRandom().shuffle(chars)
    return "".join(chars)


def _safe_next(request, fallback="core:home"):
    target = request.POST.get("next") or request.GET.get("next")
    if target and url_has_allowed_host_and_scheme(target, {request.get_host()}, require_https=request.is_secure()):
        return target
    return fallback


def _complete_login(request, user, site, next_url):
    login(request, user)
    request.session["ua"] = user_agent_fingerprint(request)
    request.session["site_id"] = site.pk
    if cluster.is_writable():
        user.register_success()
    log_event(request, A.CONNEXION, user=user, object_type="session", details=f"Site actif : {site.nom}")
    if user.must_change_password:
        messages.info(request, "Première connexion ou mot de passe réinitialisé : choisissez un nouveau mot de passe.")
        return redirect("accounts:password_change")
    return redirect(next_url)


@login_not_required
@require_http_methods(["GET", "POST"])
def login_view(request):
    if request.user.is_authenticated:
        return redirect("core:home")
    form = LoginForm(request.POST or None)
    next_url = _safe_next(request)
    if request.method == "POST" and form.is_valid():
        ip_key = f"sp-login-ip:{client_ip(request)}"
        username = form.cleaned_data["username"].strip().lower()
        if cache.get(ip_key, 0) >= settings.LOGIN_IP_MAX_ATTEMPTS:
            log_event(request, A.ECHEC_CONNEXION, username=username, resultat=AuditEvent.Resultat.REFUS,
                      details="Trop de tentatives depuis cette adresse")
            form.add_error(None, NEUTRAL_ERROR)
            return render(request, "accounts/login.html", {"form": form, "next": next_url}, status=429)
        candidate = User.objects.filter(username__iexact=username).first()
        if candidate is not None and candidate.is_locked:
            log_event(request, A.ECHEC_CONNEXION, username=candidate.username, resultat=AuditEvent.Resultat.REFUS,
                      details="Tentative sur compte temporairement verrouillé")
            form.add_error(None, NEUTRAL_ERROR)
        else:
            user = authenticate(
                request, username=candidate.username if candidate else username,
                password=form.cleaned_data["password"],
            )
            if user is None:
                cache.set(ip_key, cache.get(ip_key, 0) + 1, 900)
                locked = candidate.register_failure() if candidate and cluster.is_writable() else False
                log_event(request, A.ECHEC_CONNEXION, username=username, resultat=AuditEvent.Resultat.ECHEC,
                          details="Identifiants invalides ou compte inactif")
                if locked:
                    log_event(request, A.VERROUILLAGE, username=candidate.username, resultat=AuditEvent.Resultat.REFUS,
                              object_type="compte", object_id=candidate.pk,
                              details=f"Verrouillage {settings.LOGIN_LOCK_MINUTES} min après échecs répétés")
                form.add_error(None, NEUTRAL_ERROR)
            elif user.totp_enabled:
                request.session.cycle_key()
                request.session[PENDING_2FA] = {
                    "uid": user.pk, "site": form.cleaned_data["site"].pk, "at": datetime.now().isoformat(),
                    "next": next_url, "tries": 0,
                }
                return redirect("accounts:totp")
            else:
                return _complete_login(request, user, form.cleaned_data["site"], next_url)
    return render(request, "accounts/login.html", {"form": form, "next": next_url})


@login_not_required
@require_http_methods(["GET", "POST"])
def totp_view(request):
    pending = request.session.get(PENDING_2FA)
    if not pending or datetime.now() - datetime.fromisoformat(pending["at"]) > timedelta(minutes=5):
        request.session.pop(PENDING_2FA, None)
        messages.warning(request, "La vérification a expiré. Reconnectez-vous.")
        return redirect("accounts:login")
    user = get_object_or_404(User, pk=pending["uid"], is_active=True)
    form = TotpForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        if totp.verify(user.totp_secret, form.cleaned_data["code"]):
            request.session.pop(PENDING_2FA, None)
            site = get_object_or_404(Site, pk=pending["site"])
            return _complete_login(request, user, site, pending["next"])
        pending["tries"] += 1
        request.session[PENDING_2FA] = pending
        log_event(request, A.ECHEC_CONNEXION, username=user.username, resultat=AuditEvent.Resultat.ECHEC,
                  details="Code de double authentification invalide")
        if pending["tries"] >= 5:
            request.session.pop(PENDING_2FA, None)
            if cluster.is_writable():
                user.register_failure()
            messages.error(request, NEUTRAL_ERROR)
            return redirect("accounts:login")
        form.add_error("code", "Code invalide ou expiré.")
    return render(request, "accounts/totp.html", {"form": form})


@require_POST
def logout_view(request):
    log_event(request, A.DECONNEXION, object_type="session")
    logout(request)
    messages.success(request, "Vous êtes déconnecté. Pensez à fermer le navigateur sur un poste partagé.")
    return redirect("accounts:login")


@require_http_methods(["GET", "POST"])
def password_change_view(request):
    form = SecurePasswordChangeForm(request.user, request.POST or None)
    if request.method == "POST" and form.is_valid():
        with atomic():
            user = form.save()
            user.must_change_password = False
            user.password_changed_at = datetime.now()
            user.save(update_fields=["must_change_password", "password_changed_at"])
        update_session_auth_hash(request, user)
        log_event(request, A.MODIFICATION, object_type="compte", object_id=user.pk, details="Changement de mot de passe")
        messages.success(request, "Mot de passe mis à jour.")
        return redirect("core:home")
    return render(request, "accounts/password_change.html", {"form": form})


@require_http_methods(["GET", "POST"])
def security_view(request):
    user = request.user
    setup_secret = request.session.get("sp_totp_setup")
    form = TotpForm(request.POST or None)
    if request.method == "POST":
        action = request.POST.get("action")
        if action == "start" and not user.totp_enabled:
            request.session["sp_totp_setup"] = totp.generate_secret()
            return redirect("accounts:security")
        if action == "confirm" and setup_secret and form.is_valid():
            if totp.verify(setup_secret, form.cleaned_data["code"]):
                user.totp_secret, user.totp_enabled = setup_secret, True
                user.save(update_fields=["totp_secret", "totp_enabled"])
                request.session.pop("sp_totp_setup", None)
                log_event(request, A.MODIFICATION, object_type="compte", object_id=user.pk,
                          details="Activation de la double authentification")
                messages.success(request, "Double authentification activée.")
                return redirect("accounts:security")
            form.add_error("code", "Code invalide : vérifiez l'heure de votre téléphone.")
        if action == "disable" and user.totp_enabled and form.is_valid():
            if totp.verify(user.totp_secret, form.cleaned_data["code"]):
                user.totp_secret, user.totp_enabled = "", False
                user.save(update_fields=["totp_secret", "totp_enabled"])
                log_event(request, A.MODIFICATION, object_type="compte", object_id=user.pk,
                          details="Désactivation de la double authentification")
                messages.success(request, "Double authentification désactivée.")
                return redirect("accounts:security")
            form.add_error("code", "Code invalide.")
        if action == "cancel":
            request.session.pop("sp_totp_setup", None)
            return redirect("accounts:security")
    context = {"form": form, "setup_secret": setup_secret}
    if setup_secret:
        context["setup_secret_display"] = totp.format_secret(setup_secret)
        context["setup_uri"] = totp.provisioning_uri(setup_secret, user.username)
    recent = AuditEvent.objects.filter(username=user.username, action__in=[A.CONNEXION, A.ECHEC_CONNEXION]).order_by("-id")[:8]
    context["recent_logins"] = recent
    return render(request, "accounts/security.html", context)


@require("admin.users")
def user_list(request):
    qs = User.objects.select_related("site").order_by("last_name", "first_name")
    q = request.GET.get("q", "").strip()
    role = request.GET.get("role", "")
    site = request.GET.get("site", "")
    etat = request.GET.get("etat", "")
    if q:
        qs = qs.filter(Q(username__icontains=q) | Q(last_name__icontains=q) | Q(first_name__icontains=q))
    if role:
        qs = qs.filter(role=role)
    if site:
        qs = qs.filter(site_id=site)
    if etat == "actif":
        qs = qs.filter(is_active=True)
    elif etat == "suspendu":
        qs = qs.filter(is_active=False)
    elif etat == "revue":
        limit = datetime.now() - timedelta(days=90)
        qs = qs.filter(is_active=True).filter(Q(last_login__lt=limit) | Q(last_login__isnull=True, date_joined__lt=limit))
    elif etat == "verrouille":
        qs = qs.filter(locked_until__gt=datetime.now())
    page = Paginator(qs, 25).get_page(request.GET.get("page"))
    stats = {
        "total": User.objects.count(),
        "actifs": User.objects.filter(is_active=True).count(),
        "verrouilles": User.objects.filter(locked_until__gt=datetime.now()).count(),
        "privilegies_sans_2fa": User.objects.filter(is_active=True, role__in=[Role.ADMIN, Role.DIRECTION], totp_enabled=False).count(),
    }
    return render(request, "accounts/user_list.html", {
        "page": page, "roles": Role.choices, "sites": Site.objects.all(), "stats": stats,
        "filters": {"q": q, "role": role, "site": site, "etat": etat},
    })


@require("admin.users")
@require_http_methods(["GET", "POST"])
def user_create(request):
    form = UserCreateForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        password = generate_temporary_password()
        with atomic():
            user = form.save(commit=False)
            user.set_password(password)
            user.must_change_password = True
            user.save()
        log_event(request, A.ADMINISTRATION, object_type="compte", object_id=user.pk,
                  details=f"Création du compte {user.username} (rôle {user.get_role_display()}, site {user.site.code})")
        request.session[TEMP_CREDENTIAL] = {"uid": user.pk, "password": password}
        messages.success(request, "Compte créé. Communiquez le mot de passe provisoire par un canal sûr.")
        return redirect("accounts:user_detail", pk=user.pk)
    return render(request, "generic_form.html", {
        "form": form, "title": "Créer un compte", "eyebrow": "ADMINISTRATION DES UTILISATEURS",
        "subtitle": "Un compte nominatif par professionnel. Le mot de passe provisoire devra être changé à la première connexion.",
        "submit_label": "Créer le compte", "cancel_url": "accounts:user_list",
    })


@require("admin.users")
def user_detail(request, pk):
    account = get_object_or_404(User.objects.select_related("site"), pk=pk)
    credential = request.session.pop(TEMP_CREDENTIAL, None)
    if credential and credential.get("uid") != account.pk:
        credential = None
    events = AuditEvent.objects.filter(username=account.username).order_by("-id")[:15]
    return render(request, "accounts/user_detail.html", {"account": account, "credential": credential, "events": events})


@require("admin.users")
@require_http_methods(["GET", "POST"])
def user_edit(request, pk):
    account = get_object_or_404(User, pk=pk)
    before = {"role": account.role, "site": account.site_id}
    form = UserUpdateForm(request.POST or None, instance=account, editor=request.user)
    if request.method == "POST" and form.is_valid():
        account = form.save()
        changes = []
        if before["role"] != account.role:
            changes.append(f"rôle {Role(before['role']).label} → {account.get_role_display()}")
        if before["site"] != account.site_id:
            changes.append(f"site → {account.site.code}")
        log_event(request, A.ADMINISTRATION, object_type="compte", object_id=account.pk,
                  details=f"Modification du compte {account.username}" + (f" ({', '.join(changes)})" if changes else ""))
        messages.success(request, "Compte mis à jour.")
        return redirect("accounts:user_detail", pk=account.pk)
    return render(request, "generic_form.html", {
        "form": form, "title": f"Modifier {account.display_name}", "eyebrow": "ADMINISTRATION DES UTILISATEURS",
        "subtitle": "Principe du moindre privilège : attribuez uniquement le rôle nécessaire à la fonction.",
        "submit_label": "Enregistrer", "cancel_url": "accounts:user_list",
    })


@require("admin.users")
@require_POST
def user_toggle_active(request, pk):
    account = get_object_or_404(User, pk=pk)
    if account.pk == request.user.pk:
        messages.error(request, "Vous ne pouvez pas désactiver votre propre compte.")
        return redirect("accounts:user_detail", pk=pk)
    account.is_active = not account.is_active
    account.deactivated_at = None if account.is_active else datetime.now()
    account.deactivated_by = "" if account.is_active else request.user.username
    account.save(update_fields=["is_active", "deactivated_at", "deactivated_by"])
    verb = "Réactivation" if account.is_active else "Désactivation"
    log_event(request, A.ADMINISTRATION, object_type="compte", object_id=account.pk, details=f"{verb} du compte {account.username}")
    messages.success(request, f"{verb} effectuée.")
    return redirect("accounts:user_detail", pk=pk)


@require("admin.users")
@require_POST
def user_reset_password(request, pk):
    account = get_object_or_404(User, pk=pk)
    password = generate_temporary_password()
    account.set_password(password)
    account.must_change_password = True
    account.failed_login_attempts = 0
    account.locked_until = None
    account.save(update_fields=["password", "must_change_password", "failed_login_attempts", "locked_until"])
    log_event(request, A.ADMINISTRATION, object_type="compte", object_id=account.pk,
              details=f"Réinitialisation du mot de passe de {account.username}")
    request.session[TEMP_CREDENTIAL] = {"uid": account.pk, "password": password}
    messages.success(request, "Mot de passe réinitialisé. Les sessions ouvertes de cet utilisateur sont invalidées.")
    return redirect("accounts:user_detail", pk=pk)


@require("admin.users")
@require_POST
def user_unlock(request, pk):
    account = get_object_or_404(User, pk=pk)
    account.locked_until = None
    account.failed_login_attempts = 0
    account.save(update_fields=["locked_until", "failed_login_attempts"])
    log_event(request, A.ADMINISTRATION, object_type="compte", object_id=account.pk, details=f"Déverrouillage de {account.username}")
    messages.success(request, "Compte déverrouillé.")
    return redirect("accounts:user_detail", pk=pk)


@require("admin.users", "audit.all")
def roles_view(request):
    counts = dict(User.objects.filter(is_active=True).values_list("role").annotate(n=Count("id")))
    cards = []
    for role in Role:
        icon, css, text, permission = ROLE_DESCRIPTIONS[role]
        cards.append({"label": role.label, "icon": icon, "css": css, "text": text, "permission": permission,
                      "count": counts.get(role.value, 0)})
    return render(request, "accounts/roles.html", {
        "cards": cards, "roles": Role.choices, "matrix": matrix(), "sql_tests": request.session.pop("sp_sql_tests", None),
    })


@require("admin.sites")
def sites_view(request):
    return render(request, "accounts/sites.html", {
        "sites": Site.objects.annotate(n_personnel=Count("personnel", distinct=True)),
        "types_examen": TypeExamen.objects.all(),
        "prestations": Prestation.objects.all(),
    })


REFERENTIALS = {
    "site": (Site, SiteForm, "site"),
    "type-examen": (TypeExamen, TypeExamenForm, "type d'examen"),
    "prestation": (Prestation, PrestationForm, "prestation"),
}


@require("admin.sites")
@require_http_methods(["GET", "POST"])
def referential_edit(request, kind, pk=None):
    if kind not in REFERENTIALS:
        return redirect("accounts:sites")
    model, form_class, label = REFERENTIALS[kind]
    instance = get_object_or_404(model, pk=pk) if pk else None
    form = form_class(request.POST or None, instance=instance)
    if request.method == "POST" and form.is_valid():
        obj = form.save()
        log_event(request, A.ADMINISTRATION, object_type=kind, object_id=obj.pk,
                  details=f"{'Modification' if instance else 'Création'} {label} : {obj}")
        messages.success(request, "Référentiel enregistré.")
        return redirect("accounts:sites")
    return render(request, "generic_form.html", {
        "form": form, "title": f"{'Modifier' if instance else 'Ajouter'} : {label}", "eyebrow": "SITES & RÉFÉRENTIELS",
        "subtitle": "Les identifiants (codes) doivent rester uniques dans tout le réseau.",
        "submit_label": "Enregistrer", "cancel_url": "accounts:sites",
    })


@require("admin.users")
@require_POST
def sql_privilege_test(request):
    from apps.core.sqlsecurity import run_privilege_tests

    results = run_privilege_tests()
    passed = sum(1 for r in results if r["ok"])
    request.session["sp_sql_tests"] = {"at": datetime.now().strftime("%d/%m/%Y %H:%M:%S"), "results": results}
    log_event(request, A.ADMINISTRATION, object_type="sql_privileges",
              resultat=AuditEvent.Resultat.SUCCES if passed == len(results) else AuditEvent.Resultat.ECHEC,
              details=f"Tests des privilèges SQL : {passed}/{len(results)} conformes")
    messages.success(request, f"Tests des privilèges SQL : {passed}/{len(results)} conformes à la matrice des droits.")
    return redirect("accounts:roles")
