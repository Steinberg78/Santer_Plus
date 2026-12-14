from datetime import date, datetime, time, timedelta

from django.conf import settings
from django.db.models import Count, Q, Sum
from django.http import HttpResponse
from django.shortcuts import render
from django.urls import reverse

from apps.accounts.models import User
from apps.audit.models import AuditEvent
from apps.billing.models import Facture, Paiement
from apps.clinical.models import Consultation, Examen, Hospitalisation, Patient, Prescription, SoinInfirmier
from apps.continuity.cluster import cluster
from apps.continuity.models import BackupRecord
from apps.continuity.replication import replication_status

from .access import require
from .models import Site
from .roles import Role

WEEKDAYS = ["Lun.", "Mar.", "Mer.", "Jeu.", "Ven.", "Sam.", "Dim."]


def _today_bounds():
    start = datetime.combine(date.today(), time.min)
    return start, start + timedelta(days=1)


def _site_occupancy():
    active = dict(
        Hospitalisation.objects.filter(statut=Hospitalisation.Statut.EN_COURS)
        .values_list("site_id").annotate(n=Count("id"))
    )
    rows = []
    for site in Site.objects.filter(actif=True):
        occupied = active.get(site.pk, 0)
        rate = round(100 * occupied / site.capacite_lits) if site.capacite_lits else 0
        rows.append({"site": site, "occupied": occupied, "rate": rate})
    return rows


def service_summary():
    state = cluster.snapshot()
    labels = {
        "normal": ("disponible", "done"),
        "degraded": ("lecture seule (primaire indisponible)", "blocked"),
        "failover": ("assuré par la réplique", "pending"),
        "resync": ("resynchronisation en cours", "pending"),
    }
    label, css = labels[state["mode"]]
    return {"mode": state["mode"], "label": label, "css": css}


def _stats_for(user, site):
    start, end = _today_bounds()
    role = user.role
    if role in (Role.MEDECIN, Role.INFIRMIER):
        patient_ids = set(Consultation.objects.filter(site=site, date_heure__gte=start, date_heure__lt=end).values_list("patient_id", flat=True))
        patient_ids |= set(SoinInfirmier.objects.filter(site=site, date_heure__gte=start, date_heure__lt=end).values_list("patient_id", flat=True))
        hospit = Hospitalisation.objects.filter(site=site, statut=Hospitalisation.Statut.EN_COURS).count()
        return [
            ("Patients suivis aujourd'hui", len(patient_ids), "♙", "blue", f"Site de {site.ville}"),
            ("Consultations du jour", Consultation.objects.filter(site=site, date_heure__gte=start, date_heure__lt=end).count(), "✚", "green", "Toutes spécialités"),
            ("Examens en attente", Examen.objects.filter(site=site, statut=Examen.Statut.EN_COURS).count(), "⌕", "purple", "Résultats à saisir"),
            ("Patients hospitalisés", hospit, "▣", "orange", f"Sur {site.capacite_lits} lits"),
        ]
    if role == Role.CAISSIER:
        factures = Facture.objects.filter(site=site, date_emission__gte=start, date_emission__lt=end).exclude(statut=Facture.Statut.ANNULEE)
        encaisse = Paiement.objects.filter(site=site, date_paiement__gte=start, date_paiement__lt=end).aggregate(t=Sum("montant"))["t"] or 0
        impayes = Facture.objects.filter(site=site, statut__in=[Facture.Statut.EMISE, Facture.Statut.PARTIELLE])
        return [
            ("Factures du jour", factures.count(), "₣", "blue", f"Site de {site.ville}"),
            ("Encaissé aujourd'hui", f"{encaisse:,}".replace(",", " "), "◎", "green", "FCFA"),
            ("Factures non soldées", impayes.count(), "◷", "orange", "À relancer"),
            ("Patients enregistrés", Patient.objects.filter(actif=True).count(), "♙", "purple", "Réseau Santé Plus"),
        ]
    if role == Role.ADMIN:
        status = replication_status()
        lag = status["primary"]["lag_seconds"] if status["primary"] else None
        last = BackupRecord.objects.filter(kind=BackupRecord.Kind.FULL, status=BackupRecord.Status.SUCCESS).first()
        return [
            ("Comptes actifs", User.objects.filter(is_active=True).count(), "♟", "blue", "Comptes nominatifs"),
            ("Comptes verrouillés", User.objects.filter(locked_until__gt=datetime.now()).count(), "⊘", "orange", "Échecs répétés"),
            ("Retard de réplication", f"{lag:.0f} s" if lag is not None else "—", "⟳", "green", status["state"]["mode"]),
            ("Dernière sauvegarde", f"{last.started_at:%d/%m %H:%M}" if last else "Aucune", "▤", "purple", "Complète chiffrée"),
        ]
    week = datetime.now() - timedelta(days=7)
    return [
        ("Patients enregistrés", Patient.objects.filter(actif=True).count(), "♙", "blue", "Deux établissements"),
        ("Consultations (7 j)", Consultation.objects.filter(date_heure__gte=week).count(), "✚", "green", "Réseau"),
        ("Hospitalisations en cours", Hospitalisation.objects.filter(statut=Hospitalisation.Statut.EN_COURS).count(), "▣", "purple", "Tous sites"),
        ("Accès refusés (24 h)", AuditEvent.objects.filter(resultat=AuditEvent.Resultat.REFUS, horodatage__gte=datetime.now() - timedelta(days=1)).count(), "♢", "orange", "Contrôle d'accès"),
    ]


QUICK_ACTIONS = [
    ("patient.create", "clinical:create", "＋", "pale-blue", "Ajouter un patient", "Créer un nouveau dossier"),
    ("patient.search", "clinical:search", "⌕", "pale-green", "Rechercher un dossier", "Par identifiant ou identité"),
    ("activity.view", "clinical:activity", "▤", "pale-purple", "Listes de travail", "Activité clinique du site"),
    ("billing.manage", "billing:create", "₣", "pale-purple", "Nouvelle facture", "Émettre et encaisser"),
    ("admin.users", "accounts:user_create", "♟", "pale-blue", "Créer un compte", "Compte nominatif"),
    ("continuity.manage", "continuity:dashboard", "⟳", "pale-green", "Continuité de service", "Réplication et sauvegardes"),
    ("audit.all", "audit:list", "♢", "pale-purple", "Consulter les accès", "Journal d'audit"),
    ("reports.aggregated", "reports:index", "▥", "pale-green", "Rapports", "Indicateurs et requêtes"),
]


def _notifications(user, site):
    items = []
    if user.role == Role.MEDECIN:
        recent = Examen.objects.filter(
            prescripteur=user, statut=Examen.Statut.REALISE, updated_at__gte=datetime.now() - timedelta(days=2)
        ).count()
        if recent:
            items.append(("secure", f"{recent} résultat(s) d'examen disponible(s) pour vos patients", reverse("clinical:activity")))
        overdue = Consultation.objects.filter(medecin=user, prochain_controle__lt=date.today()).values("patient").distinct().count()
        if overdue and user.can("reports.nominative"):
            items.append(("pending", f"{overdue} patient(s) avec un contrôle dépassé", reverse("reports:query", args=["relances"])))
    if user.role == Role.INFIRMIER:
        pending = Prescription.objects.filter(site=site, statut=Prescription.Statut.EN_COURS).count()
        if pending:
            items.append(("pending", f"{pending} prescription(s) en cours sur le site", reverse("clinical:activity")))
    if user.role == Role.CAISSIER:
        unpaid = Facture.objects.filter(site=site, statut__in=[Facture.Statut.EMISE, Facture.Statut.PARTIELLE]).count()
        if unpaid:
            items.append(("pending", f"{unpaid} facture(s) non soldée(s)", f"{reverse('billing:list')}?statut=emise"))
    if user.role == Role.ADMIN:
        status = replication_status()
        if status["state"]["mode"] != "normal":
            items.append(("blocked", "Cluster hors fonctionnement normal : voir la continuité de service", reverse("continuity:dashboard")))
        elif status["lag_alert"]:
            items.append(("blocked", "Retard de réplication supérieur au seuil d'alerte", reverse("continuity:dashboard")))
        if status["primary"] and status["primary"]["error"]:
            items.append(("blocked", "Erreur de synchronisation à traiter", reverse("continuity:dashboard")))
        last = BackupRecord.objects.filter(kind=BackupRecord.Kind.FULL).first()
        if last is None or last.status == BackupRecord.Status.FAILED or last.started_at < datetime.now() - timedelta(days=1):
            items.append(("pending", "Aucune sauvegarde complète réussie dans les dernières 24 h", reverse("continuity:dashboard")))
        restore = BackupRecord.objects.filter(kind=BackupRecord.Kind.RESTORE_TEST, status=BackupRecord.Status.SUCCESS).first()
        if restore is None or restore.started_at < datetime.now() - timedelta(days=30):
            items.append(("pending", "Test de restauration à réaliser (plus de 30 jours)", reverse("continuity:dashboard")))
        locked = User.objects.filter(locked_until__gt=datetime.now()).count()
        if locked:
            items.append(("pending", f"{locked} compte(s) verrouillé(s)", f"{reverse('accounts:user_list')}?etat=verrouille"))
        no_mfa = User.objects.filter(is_active=True, role__in=[Role.ADMIN, Role.DIRECTION], totp_enabled=False).count()
        if no_mfa:
            items.append(("pending", f"{no_mfa} compte(s) privilégié(s) sans double authentification", reverse("accounts:user_list")))
    if user.role == Role.DIRECTION:
        refused = AuditEvent.objects.filter(resultat=AuditEvent.Resultat.REFUS, horodatage__gte=datetime.now() - timedelta(days=1)).count()
        if refused:
            items.append(("blocked", f"{refused} accès refusé(s) au cours des dernières 24 h", f"{reverse('audit:list')}?resultat=refus"))
    if user.is_privileged and not user.totp_enabled:
        items.append(("pending", "Activez la double authentification sur votre compte privilégié", reverse("accounts:security")))
    return items


def home(request):
    user = request.user
    site = request.active_site or user.site
    context = {
        "stats": _stats_for(user, site),
        "quick_actions": [a for a in QUICK_ACTIONS if user.can(a[0])][:4],
        "notifications": _notifications(user, site),
        "occupancy": _site_occupancy(),
        "service": service_summary(),
    }
    if user.role == Role.MEDECIN:
        context["recent_consultations"] = Consultation.objects.filter(medecin=user).select_related("patient", "site")[:6]
    return render(request, "core/home.html", context)


@require("dashboard.analytics")
def dashboard(request):
    today = date.today()
    days = [today - timedelta(days=i) for i in range(6, -1, -1)]
    start = datetime.combine(days[0], time.min)
    per_day = {d: 0 for d in days}
    for dt in Consultation.objects.filter(date_heure__gte=start).values_list("date_heure", flat=True):
        per_day[dt.date()] = per_day.get(dt.date(), 0) + 1
    peak = max(per_day.values()) or 1
    scale = max(4, ((peak + 3) // 4) * 4)
    bars = [{"label": WEEKDAYS[d.weekday()], "value": per_day[d], "height": round(100 * per_day[d] / scale), "today": d == today} for d in days]
    by_site = list(Site.objects.filter(actif=True).annotate(n=Count("patients_crees")).values("nom", "ville", "n"))
    total = sum(s["n"] for s in by_site) or 1
    cumulative, gradient = 0, []
    colors = ["#4d94c9", "#2caf82", "#d7b15d", "#8d79c4"]
    for i, s in enumerate(by_site):
        s["pct"] = round(100 * s["n"] / total)
        s["color"] = colors[i % len(colors)]
        gradient.append(f"{s['color']} {cumulative}% {cumulative + s['pct']}%")
        cumulative += s["pct"]
    month_start = today.replace(day=1)
    revenue = Paiement.objects.filter(date_paiement__gte=month_start).aggregate(t=Sum("montant"))["t"] or 0
    recent = AuditEvent.objects.filter(
        action__in=[AuditEvent.Action.CREATION, AuditEvent.Action.MODIFICATION, AuditEvent.Action.CONTINUITE, AuditEvent.Action.REFUS]
    ).order_by("-id")[:8]
    context = {
        "kpis": [
            ("Patients", Patient.objects.filter(actif=True).count(), "♙", "blue", "Dossiers actifs"),
            ("Consultations (7 j)", sum(per_day.values()), "✚", "green", "Deux sites"),
            ("Hospitalisations", Hospitalisation.objects.filter(statut=Hospitalisation.Statut.EN_COURS).count(), "▣", "purple",
             f"{sum(s.capacite_lits for s in Site.objects.filter(actif=True))} lits au total"),
            ("Personnel actif", User.objects.filter(is_active=True, role__in=[Role.MEDECIN, Role.INFIRMIER]).count(), "♧", "orange", "Médecins et infirmiers"),
        ],
        "bars": bars, "scale": [scale, scale * 3 // 4, scale // 2, scale // 4, 0],
        "by_site": by_site, "donut": ", ".join(gradient) or "#e8efed 0 100%", "patients_total": sum(s["n"] for s in by_site),
        "occupancy": _site_occupancy(),
        "revenue": revenue if request.user.role in (Role.DIRECTION, Role.ADMIN) else None,
        "recent": recent,
        "service": service_summary(),
    }
    return render(request, "core/dashboard.html", context)


def clinics(request):
    since = datetime.now() - timedelta(days=30)
    occupancy = {row["site"].pk: row for row in _site_occupancy()}
    cards = []
    for index, site in enumerate(Site.objects.filter(actif=True), start=1):
        staff = User.objects.filter(site=site, is_active=True)
        cards.append({
            "site": site, "index": index,
            "patients": Patient.objects.filter(site_creation=site).count(),
            "soignants": staff.filter(role__in=[Role.MEDECIN, Role.INFIRMIER]).count(),
            "personnel": staff.count(),
            "consultations": Consultation.objects.filter(site=site, date_heure__gte=since).count(),
            "occupancy": occupancy.get(site.pk),
            "image": "img/clinic-douala.svg" if index % 2 else "img/clinic-yaounde.svg",
        })
    status = replication_status()
    return render(request, "core/clinics.html", {"cards": cards, "status": status, "service": service_summary()})


def session_ping(request):
    return HttpResponse(status=204)


def guide(request):
    return render(request, "core/guide.html")


def error_403(request, exception=None):
    return render(request, "errors/403.html", {"message": str(exception) if exception else ""}, status=403)


def error_404(request, exception=None):
    return render(request, "errors/404.html", status=404)


def error_500(request):
    return render(request, "errors/500.html", status=500)
