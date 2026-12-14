import csv
from datetime import date, datetime, timedelta

from django.contrib import messages
from django.http import Http404, HttpResponse
from django.shortcuts import redirect, render
from django.urls import reverse

from apps.audit.models import AuditEvent
from apps.audit.services import log_event
from apps.clinical.models import Examen, Hospitalisation, Patient
from apps.core.access import ensure, is_justified, require
from apps.core.models import Site
from apps.core.templatetags.sp import cell

from .queries import QUERIES, default_period, run

A = AuditEvent.Action


@require("reports.aggregated")
def index(request):
    month_start = date.today().replace(day=1)
    capacity = sum(s.capacite_lits for s in Site.objects.filter(actif=True))
    occupied = Hospitalisation.objects.filter(statut=Hospitalisation.Statut.EN_COURS).count()
    rows, _, _ = run("relances", {})
    kpis = [
        ("Patients suivis", Patient.objects.filter(actif=True).count(), "♙", "blue", "Dans les deux cliniques"),
        ("Lits occupés", occupied, "▣", "green", f"Sur {capacity} lits disponibles"),
        ("Patients à relancer", len(rows), "◷", "orange", "Suivi à planifier"),
        ("Examens réalisés", Examen.objects.exclude(statut=Examen.Statut.EN_COURS).filter(date_realisation__gte=month_start).count(),
         "⌕", "purple", "Ce mois-ci"),
    ]
    queries = [dict(key=k, **v, allowed=request.user.can(v["capability"])) for k, v in QUERIES.items()]
    return render(request, "reports/index.html", {"kpis": kpis, "queries": queries})


def _params(request, key):
    query = QUERIES[key]
    params, context = {}, {}
    if query.get("needs_period"):
        du, au = default_period()
        try:
            du = date.fromisoformat(request.GET.get("du") or du.isoformat())
            au = date.fromisoformat(request.GET.get("au") or au.isoformat())
        except ValueError:
            messages.error(request, "Période invalide : période par défaut appliquée.")
            du, au = default_period()
        params.update(du=datetime.combine(du, datetime.min.time()), au=datetime.combine(au + timedelta(days=1), datetime.min.time()))
        context.update(du=du, au=au)
    if query.get("needs_patient"):
        identifiant = request.GET.get("patient", "").strip().upper()
        context["identifiant"] = identifiant
        if identifiant:
            patient = Patient.objects.filter(identifiant=identifiant).first()
            if patient is None:
                messages.error(request, "Identifiant patient inconnu.")
                return None, context
            context["patient"] = patient
            params["patient_id"] = patient.pk
        else:
            return None, context
    return params, context


@require("reports.aggregated", "reports.nominative")
def query(request, key):
    if key not in QUERIES:
        raise Http404
    definition = QUERIES[key]
    ensure(request, definition["capability"], object_type=f"rapport:{key}")
    params, context = _params(request, key)
    patient = context.get("patient")
    if patient is not None and not is_justified(request, patient):
        return redirect(f"{reverse('clinical:access', args=[patient.identifiant])}?next={request.get_full_path()}")
    rows, explain_columns, explain = ([], [], [])
    if params is not None:
        rows, explain_columns, explain = run(key, params)
        log_event(request, A.CONSULTATION, object_type=f"rapport:{key}", patient=patient,
                  details=f"{definition['title']} — {len(rows)} ligne(s)")
        if request.GET.get("format") == "csv":
            return _csv(request, key, definition, rows, patient)
    context.update({
        "key": key, "definition": definition, "rows": rows, "executed": params is not None,
        "explain_columns": explain_columns, "explain": explain, "sql": definition["sql"].strip(),
    })
    return render(request, "reports/query.html", context)


def _csv(request, key, definition, rows, patient):
    response = HttpResponse(content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = f'attachment; filename="rapport_{key}_{date.today():%Y%m%d}.csv"'
    response.write("﻿")
    writer = csv.writer(response, delimiter=";")
    writer.writerow(definition["columns"])
    for row in rows:
        writer.writerow([cell(v) for v in row])
    log_event(request, A.EXPORT, object_type=f"rapport:{key}", patient=patient,
              details=f"Export CSV « {definition['title']} » — {len(rows)} ligne(s)")
    return response
