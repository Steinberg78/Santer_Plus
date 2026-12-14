import csv
from datetime import date, datetime, time, timedelta

from django.contrib import messages
from django.core.paginator import Paginator

from django.db.models import Q, Sum
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_http_methods, require_POST

from apps.audit.models import AuditEvent
from apps.audit.services import log_event
from apps.core.access import ensure_any, is_justified, require
from apps.core.db import atomic
from apps.core.models import ConcurrentModificationError, Site

from .forms import CancelForm, InvoicePatientForm, LineFormSet, PaymentForm
from .models import Facture, LigneFacture, Paiement

A = AuditEvent.Action


def _site(request):
    return request.active_site or request.user.site


def _filtered(request):
    qs = Facture.objects.select_related("patient", "site", "caissier")
    f = {k: request.GET.get(k, "").strip() for k in ("q", "statut", "site", "du", "au")}
    if f["q"]:
        qs = qs.filter(Q(numero__icontains=f["q"]) | Q(patient__identifiant__iexact=f["q"]))
    if f["statut"]:
        qs = qs.filter(statut=f["statut"])
    if f["site"]:
        qs = qs.filter(site_id=f["site"])
    if f["du"]:
        qs = qs.filter(date_emission__gte=f["du"])
    if f["au"]:
        qs = qs.filter(date_emission__lt=date.fromisoformat(f["au"]) + timedelta(days=1))
    return qs, f


@require("billing.manage")
def invoice_list(request):
    qs, filters = _filtered(request)
    site = _site(request)
    start = datetime.combine(date.today(), time.min)
    today_payments = Paiement.objects.filter(site=site, date_paiement__gte=start)
    stats = {
        "factures_jour": Facture.objects.filter(site=site, date_emission__gte=start).exclude(statut=Facture.Statut.ANNULEE).count(),
        "encaisse_jour": today_payments.aggregate(t=Sum("montant"))["t"] or 0,
        "impayes": Facture.objects.filter(site=site, statut__in=[Facture.Statut.EMISE, Facture.Statut.PARTIELLE]).count(),
        "reste_du": sum(f.reste_a_payer for f in Facture.objects.filter(
            site=site, statut__in=[Facture.Statut.EMISE, Facture.Statut.PARTIELLE])),
    }
    page = Paginator(qs, 25).get_page(request.GET.get("page"))
    return render(request, "billing/list.html", {
        "page": page, "filters": filters, "statuts": Facture.Statut.choices, "sites": Site.objects.all(), "stats": stats,
    })


@require("billing.manage")
def invoice_export(request):
    qs, filters = _filtered(request)
    response = HttpResponse(content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = f'attachment; filename="factures_{date.today():%Y%m%d}.csv"'
    response.write("﻿")
    writer = csv.writer(response, delimiter=";")
    writer.writerow(["Numéro", "Date", "Site", "Patient", "Statut", "Total FCFA", "Payé FCFA", "Reste FCFA"])
    count = 0
    for f in qs.iterator():
        writer.writerow([f.numero, f"{f.date_emission:%d/%m/%Y %H:%M}", f.site.code, f.patient.identifiant,
                         f.get_statut_display(), f.montant_total, f.montant_paye, f.reste_a_payer])
        count += 1
    log_event(request, A.EXPORT, object_type="facture", details=f"Export CSV de {count} facture(s) — filtres {filters}")
    return response


@require("billing.manage")
@require_http_methods(["GET", "POST"])
def invoice_create(request):
    patient_form = InvoicePatientForm(request.POST or None, initial={"identifiant": request.GET.get("patient", "")})
    formset = LineFormSet(request.POST or None, prefix="lignes")
    if request.method == "POST" and patient_form.is_valid() and formset.is_valid():
        patient = patient_form.patient
        if not is_justified(request, patient):
            url = reverse("clinical:access", args=[patient.identifiant])
            messages.info(request, "Justifiez l'accès au dossier avant d'établir la facture.")
            return redirect(f"{url}?next={reverse('billing:create')}?patient={patient.identifiant}")
        site = _site(request)
        with atomic():
            facture = Facture.objects.create(
                patient=patient, site=site, caissier=request.user, date_emission=datetime.now().replace(microsecond=0)
            )
            for form in formset:
                prestation = form.cleaned_data.get("prestation")
                if not prestation:
                    continue
                qty = form.cleaned_data["quantite"]
                LigneFacture.objects.create(
                    facture=facture, prestation=prestation, libelle=prestation.libelle, quantite=qty,
                    prix_unitaire=prestation.tarif, montant=prestation.tarif * qty,
                )
            facture.recompute()
            facture.save()
            facture.assign_numero()
        log_event(request, A.CREATION, object_type="facture", object_id=facture.numero, patient=patient,
                  details=f"Montant {facture.montant_total} FCFA")
        messages.success(request, f"Facture {facture.numero} émise.")
        return redirect("billing:detail", pk=facture.pk)
    return render(request, "billing/create.html", {"patient_form": patient_form, "formset": formset})


@require("billing.manage", "billing.read_limited")
def invoice_detail(request, pk):
    facture = get_object_or_404(Facture.objects.select_related("patient", "site", "caissier"), pk=pk)
    ensure_any(request, "billing.manage", "billing.read_limited", object_type="facture", object_id=facture.numero,
               patient=facture.patient)
    if not is_justified(request, facture.patient):
        return redirect(f"{reverse('clinical:access', args=[facture.patient.identifiant])}?next={request.path}")
    can_manage = request.user.can("billing.manage")
    log_event(request, A.CONSULTATION, object_type="facture", object_id=facture.numero, patient=facture.patient)
    return render(request, "billing/detail.html", {
        "facture": facture, "lignes": facture.lignes.all(), "paiements": facture.paiements.select_related("caissier", "site"),
        "can_manage": can_manage,
        "payment_form": PaymentForm(facture=facture) if can_manage and facture.reste_a_payer > 0 and facture.statut != Facture.Statut.ANNULEE else None,
        "cancel_form": CancelForm() if can_manage and facture.montant_paye == 0 and facture.statut != Facture.Statut.ANNULEE else None,
    })


@require("billing.manage")
@require_POST
def invoice_pay(request, pk):
    facture = get_object_or_404(Facture.objects.select_related("patient"), pk=pk)
    form = PaymentForm(request.POST, facture=facture)
    if facture.statut == Facture.Statut.ANNULEE:
        messages.error(request, "Facture annulée : aucun encaissement possible.")
    elif form.is_valid():
        try:
            with atomic():
                locked = Facture.objects.select_for_update().get(pk=pk)
                if form.cleaned_data["montant"] > locked.reste_a_payer:
                    raise ConcurrentModificationError("Le reste à payer a changé entre-temps : rechargez la facture.")
                paiement = form.save(commit=False)
                paiement.facture, paiement.caissier, paiement.site = locked, request.user, _site(request)
                paiement.date_paiement = datetime.now().replace(microsecond=0)
                paiement.save()
                locked.recompute()
                locked.version += 1
                locked.save()
        except ConcurrentModificationError as exc:
            messages.error(request, str(exc))
        else:
            log_event(request, A.MODIFICATION, object_type="paiement", object_id=facture.numero, patient=facture.patient,
                      details=f"Encaissement {paiement.montant} FCFA ({paiement.get_mode_display()})")
            messages.success(request, "Paiement enregistré.")
    else:
        for errors in form.errors.values():
            for error in errors:
                messages.error(request, error)
    return redirect("billing:detail", pk=pk)


@require("billing.manage")
@require_POST
def invoice_cancel(request, pk):
    facture = get_object_or_404(Facture.objects.select_related("patient"), pk=pk)
    form = CancelForm(request.POST)
    if form.is_valid():
        with atomic():
            locked = Facture.objects.select_for_update().get(pk=pk)
            if locked.montant_paye > 0:
                messages.error(request, "Une facture comportant des paiements ne peut pas être annulée.")
                return redirect("billing:detail", pk=pk)
            locked.statut = Facture.Statut.ANNULEE
            locked.motif_annulation = form.cleaned_data["motif"]
            locked.version += 1
            locked.save()
        log_event(request, A.MODIFICATION, object_type="facture", object_id=facture.numero, patient=facture.patient,
                  details=f"Annulation : {form.cleaned_data['motif']}")
        messages.success(request, "Facture annulée.")
    else:
        messages.error(request, "Le motif d'annulation est obligatoire.")
    return redirect("billing:detail", pk=pk)


@require("billing.manage")
def invoice_print(request, pk):
    facture = get_object_or_404(Facture.objects.select_related("patient", "site", "caissier"), pk=pk)
    if not is_justified(request, facture.patient):
        return redirect(f"{reverse('clinical:access', args=[facture.patient.identifiant])}?next={request.path}")
    log_event(request, A.EXPORT, object_type="facture", object_id=facture.numero, patient=facture.patient,
              details="Impression de la facture")
    return render(request, "billing/print.html", {
        "facture": facture, "lignes": facture.lignes.all(), "paiements": facture.paiements.all(),
    })
