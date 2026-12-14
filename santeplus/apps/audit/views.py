import csv
from datetime import date, timedelta

from django.contrib import messages
from django.core.paginator import Paginator
from django.db.models import Q
from django.http import HttpResponse
from django.shortcuts import redirect, render
from django.views.decorators.http import require_POST

from apps.core.access import require

from .models import AuditEvent
from .services import log_event, spool_size, verify_chain

A = AuditEvent.Action
BILLING_OBJECTS = ("facture", "paiement")


def scoped_queryset(user):
    qs = AuditEvent.objects.all()
    if user.can("audit.all"):
        return qs, "Tous les événements du réseau"
    if user.can("audit.billing"):
        return qs.filter(Q(object_type__in=BILLING_OBJECTS) | Q(username=user.username)), "Événements de facturation et vos propres actions"
    return qs.filter(username=user.username), "Vos propres événements"


def _filter(request, qs):
    f = {k: request.GET.get(k, "").strip() for k in ("utilisateur", "patient", "action", "resultat", "du", "au")}
    if f["utilisateur"]:
        qs = qs.filter(username__icontains=f["utilisateur"])
    if f["patient"]:
        qs = qs.filter(patient_identifiant__iexact=f["patient"])
    if f["action"]:
        qs = qs.filter(action=f["action"])
    if f["resultat"]:
        qs = qs.filter(resultat=f["resultat"])
    try:
        if f["du"]:
            qs = qs.filter(horodatage__gte=date.fromisoformat(f["du"]))
        if f["au"]:
            qs = qs.filter(horodatage__lt=date.fromisoformat(f["au"]) + timedelta(days=1))
    except ValueError:
        messages.error(request, "Format de date invalide.")
    return qs, f


@require("audit.all", "audit.own", "audit.billing")
def audit_list(request):
    qs, scope = scoped_queryset(request.user)
    qs, filters = _filter(request, qs)
    page = Paginator(qs.order_by("-horodatage", "-id"), 50).get_page(request.GET.get("page"))
    log_event(request, A.CONSULTATION, object_type="journal_audit", details=f"Filtres : {filters}")
    return render(request, "audit/list.html", {
        "page": page, "filters": filters, "scope": scope, "actions": A.choices,
        "resultats": AuditEvent.Resultat.choices, "can_export": request.user.can("audit.all"),
        "can_verify": request.user.can("audit.verify"), "spool": spool_size(),
        "integrity": request.session.pop("sp_audit_integrity", None),
    })


@require("audit.all")
def audit_export(request):
    qs, _ = scoped_queryset(request.user)
    qs, filters = _filter(request, qs)
    response = HttpResponse(content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = f'attachment; filename="journal_audit_{date.today():%Y%m%d}.csv"'
    response.write("﻿")
    writer = csv.writer(response, delimiter=";")
    writer.writerow(["Horodatage", "Utilisateur", "Rôle", "Site", "Action", "Objet", "Id objet", "Patient",
                     "Résultat", "Motif", "Détails", "IP", "Empreinte"])
    count = 0
    for e in qs.order_by("horodatage", "id").iterator(chunk_size=2000):
        writer.writerow([f"{e.horodatage:%d/%m/%Y %H:%M:%S}", e.username, e.role, e.site_code, e.get_action_display(),
                         e.object_type, e.object_id, e.patient_identifiant, e.get_resultat_display(), e.motif,
                         e.details, e.ip or "", e.hash])
        count += 1
    log_event(request, A.EXPORT, object_type="journal_audit", details=f"Export CSV de {count} événement(s) — filtres {filters}")
    return response


@require("audit.verify")
@require_POST
def audit_verify(request):
    result = verify_chain()
    log_event(
        request, A.ADMINISTRATION, object_type="journal_audit",
        resultat=AuditEvent.Resultat.SUCCES if result["ok"] else AuditEvent.Resultat.ECHEC,
        details=f"Vérification d'intégrité : {result['total']} événements, {len(result['altered'])} altéré(s), "
                f"{len(result['orphans'])} rupture(s) de chaîne, {result['forks']} embranchement(s) de bascule",
    )
    request.session["sp_audit_integrity"] = {
        "ok": result["ok"], "total": result["total"], "altered": result["altered"][:20],
        "orphans": result["orphans"][:20], "forks": result["forks"],
    }
    return redirect("audit:list")
