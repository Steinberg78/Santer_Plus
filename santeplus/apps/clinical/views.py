from datetime import date, datetime, time, timedelta

from django.conf import settings
from django.contrib import messages

from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_http_methods

from apps.audit.models import AuditEvent
from apps.audit.services import log_event
from apps.billing.models import Facture
from apps.core.access import deny, ensure, grant_justification, is_justified, justification_motif, require
from apps.core.db import atomic
from apps.core.models import ConcurrentModificationError
from apps.core.roles import Role

from .forms import (
    AccessJustificationForm, AntecedentForm, ConsultationForm, ExamenForm, ExamenResultForm, HospitalisationForm,
    PatientForm, PatientSearchForm, PrescriptionForm, PrescriptionStatusForm, SoinForm, SortieForm,
)
from .models import Consultation, Examen, Hospitalisation, Patient, Prescription, SoinInfirmier

A = AuditEvent.Action

TABS = [
    ("identite", "Identité", ("patient.identity_min",)),
    ("historique", "Historique", ("medical.read",)),
    ("antecedents", "Antécédents", ("medical.read",)),
    ("consultations", "Consultations", ("medical.read",)),
    ("examens", "Examens", ("examen.read",)),
    ("prescriptions", "Prescriptions", ("prescription.read",)),
    ("hospitalisations", "Hospitalisations", ("hospitalisation.read",)),
    ("soins", "Soins infirmiers", ("medical.read",)),
    ("facturation", "Facturation", ("billing.read_limited", "billing.manage")),
]


def _now():
    return datetime.now().replace(second=0, microsecond=0)


def _site(request):
    return request.active_site or request.user.site


def _patient_access(request, identifiant, capability):
    patient = get_object_or_404(Patient, identifiant=identifiant)
    ensure(request, capability, object_type="patient", object_id=patient.identifiant, patient=patient)
    if not is_justified(request, patient):
        url = reverse("clinical:access", args=[patient.identifiant])
        return patient, redirect(f"{url}?next={request.get_full_path()}")
    return patient, None


def _record_act(request, patient, action, object_type, obj, details=""):
    log_event(request, action, object_type=object_type, object_id=obj.pk, patient=patient,
              motif=justification_motif(request, patient), details=details)


def _form_page(request, form, title, patient, submit_label, eyebrow="DOSSIER PATIENT", subtitle="", extra=None):
    context = {
        "form": form, "title": title, "patient": patient, "submit_label": submit_label, "eyebrow": eyebrow,
        "subtitle": subtitle, "cancel_href": reverse("clinical:detail", args=[patient.identifiant]),
    }
    context.update(extra or {})
    return render(request, "generic_form.html", context)


@require("patient.search")
def search(request):
    form = PatientSearchForm(request.GET or None)
    results, truncated = None, False
    if request.GET and form.is_valid():
        data = form.cleaned_data
        qs = Patient.objects.select_related("dernier_site", "site_creation").filter(actif=True)
        if data["identifiant"]:
            qs = qs.filter(identifiant__iexact=data["identifiant"].strip())
        if data["nom"]:
            qs = qs.filter(nom__istartswith=data["nom"].strip())
        if data["prenom"]:
            qs = qs.filter(prenom__istartswith=data["prenom"].strip())
        if data["date_naissance"]:
            qs = qs.filter(date_naissance=data["date_naissance"])
        limit = settings.PATIENT_SEARCH_LIMIT
        results = list(qs.order_by("nom", "prenom")[: limit + 1])
        truncated = len(results) > limit
        results = results[:limit]
        criteria = ", ".join(f"{k}={v}" for k, v in data.items() if v)
        log_event(request, A.RECHERCHE, object_type="patient",
                  details=f"Critères : {criteria} — {len(results)} résultat(s){' (tronqué)' if truncated else ''}")
    return render(request, "clinical/search.html", {"form": form, "results": results, "truncated": truncated})


@require("patient.create")
@require_http_methods(["GET", "POST"])
def create(request):
    form = PatientForm(request.POST or None, creating=True)
    homonyms = []
    if request.method == "POST" and form.is_valid():
        data = form.cleaned_data
        homonyms = list(Patient.objects.filter(
            nom__iexact=data["nom"], prenom__iexact=data["prenom"], date_naissance=data["date_naissance"]
        ))
        if homonyms and not data.get("confirmer_homonyme"):
            form.add_error(None, "Un dossier existe déjà avec la même identité. Vérifiez qu'il ne s'agit pas du même patient.")
        else:
            with atomic():
                patient = form.save(commit=False)
                patient.site_creation = _site(request)
                patient.created_by = request.user
                patient.dernier_site = _site(request)
                patient.date_dernier_acte = _now()
                patient.save()
                patient.assign_identifiant()
            grant_justification(request, patient, "Création du dossier")
            log_event(request, A.CREATION, object_type="patient", object_id=patient.pk, patient=patient,
                      details="Création du dossier" + (" (homonymie confirmée)" if homonyms else ""))
            messages.success(request, f"Dossier {patient.identifiant} créé.")
            return redirect("clinical:detail", identifiant=patient.identifiant)
    return render(request, "clinical/patient_form.html", {"form": form, "homonyms": homonyms, "creating": True})


@require("patient.identity_min")
@require_http_methods(["GET", "POST"])
def access(request, identifiant):
    patient = get_object_or_404(Patient.objects.select_related("dernier_site"), identifiant=identifiant)
    form = AccessJustificationForm(request.POST or None, role=request.user.role)
    next_url = request.POST.get("next") or request.GET.get("next") or reverse("clinical:detail", args=[identifiant])
    if not url_has_allowed_host_and_scheme(next_url, {request.get_host()}):
        next_url = reverse("clinical:detail", args=[identifiant])
    if request.method == "POST" and form.is_valid():
        motif = form.label()
        grant_justification(request, patient, motif)
        cross_site = patient.dernier_site_id and patient.dernier_site_id != _site(request).pk
        log_event(request, A.CONSULTATION, object_type="dossier", object_id=patient.pk, patient=patient, motif=motif,
                  details="Ouverture du dossier" + (" — accès inter-sites" if cross_site else ""))
        return redirect(next_url)
    return render(request, "clinical/access.html", {"patient": patient, "form": form, "next": next_url})


@require("patient.identity_min")
def detail(request, identifiant):
    patient, redirect_response = _patient_access(request, identifiant, "patient.identity_min")
    if redirect_response:
        return redirect_response
    user = request.user
    tabs = [(key, label) for key, label, caps in TABS if any(user.can(c) for c in caps)]
    tab = request.GET.get("onglet", "identite")
    tab_def = next((t for t in TABS if t[0] == tab), None)
    if tab_def is None:
        tab = "identite"
        tab_def = TABS[0]
    if not any(user.can(c) for c in tab_def[2]):
        deny(request, " | ".join(tab_def[2]), object_type=f"dossier:{tab}", object_id=patient.pk, patient=patient)
    context = {"patient": patient, "tabs": tabs, "tab": tab, "motif": justification_motif(request, patient)}
    last = patient.consultations.select_related("medecin", "site").first() if user.can("medical.read") else None
    context["last_consultation"] = last
    context["active_hospitalisation"] = (
        patient.hospitalisations.filter(statut=Hospitalisation.Statut.EN_COURS).select_related("site").first()
        if user.can("hospitalisation.read") else None
    )
    context["allergies"] = patient.antecedents.filter(type="allergie") if user.can("medical.read") else []
    context.update(_tab_context(request, patient, tab))
    log_event(request, A.CONSULTATION, object_type=f"dossier:{tab}", object_id=patient.pk, patient=patient,
              motif=context["motif"])
    return render(request, "clinical/detail.html", context)


def _tab_context(request, patient, tab):
    if tab == "antecedents":
        return {"antecedents": patient.antecedents.select_related("auteur", "site")}
    if tab == "consultations":
        return {"consultations": patient.consultations.select_related("medecin", "site")}
    if tab == "examens":
        return {"examens": patient.examens.select_related("type_examen", "prescripteur", "site", "saisi_par")}
    if tab == "prescriptions":
        return {"prescriptions": patient.prescriptions.select_related("prescripteur", "site", "cloture_par")}
    if tab == "hospitalisations":
        return {"hospitalisations": patient.hospitalisations.select_related("site", "medecin_responsable")}
    if tab == "soins":
        return {"soins": patient.soins.select_related("infirmier", "site", "prescription")}
    if tab == "facturation":
        return {"factures": Facture.objects.filter(patient=patient).select_related("site", "caissier")}
    if tab == "historique":
        return {"timeline": build_timeline(request.user, patient)}
    return {}


def build_timeline(user, patient):
    events = []
    for c in patient.consultations.select_related("medecin", "site"):
        events.append({"date": c.date_heure, "kind": "Consultation", "icon": "✚", "title": c.motif,
                       "detail": c.diagnostic or c.conclusion[:120], "author": c.medecin, "site": c.site,
                       "url": reverse("clinical:consultation_detail", args=[c.pk])})
    if user.can("examen.read"):
        for e in patient.examens.select_related("type_examen", "prescripteur", "site"):
            events.append({"date": e.date_prescription, "kind": "Examen", "icon": "⌕", "title": str(e.type_examen),
                           "detail": e.get_statut_display(), "author": e.prescripteur, "site": e.site})
    if user.can("prescription.read"):
        for p in patient.prescriptions.select_related("prescripteur", "site"):
            events.append({"date": p.date_prescription, "kind": "Prescription", "icon": "℞", "title": p.medicament,
                           "detail": f"{p.posologie} — {p.get_statut_display()}", "author": p.prescripteur, "site": p.site})
    if user.can("hospitalisation.read"):
        for h in patient.hospitalisations.select_related("medecin_responsable", "site"):
            events.append({"date": h.date_admission, "kind": "Admission", "icon": "▣", "title": f"{h.service} — {h.motif}",
                           "detail": f"Chambre {h.chambre}, lit {h.lit}", "author": h.medecin_responsable, "site": h.site})
            if h.date_sortie:
                events.append({"date": h.date_sortie, "kind": "Sortie", "icon": "⇥", "title": h.get_mode_sortie_display(),
                               "detail": h.compte_rendu_sortie[:120], "author": h.medecin_responsable, "site": h.site})
    for s in patient.soins.select_related("infirmier", "site"):
        events.append({"date": s.date_heure, "kind": "Soin", "icon": "♡", "title": s.get_type_soin_display(),
                       "detail": s.description, "author": s.infirmier, "site": s.site})
    return sorted(events, key=lambda e: e["date"], reverse=True)


@require("patient.identity_edit")
@require_http_methods(["GET", "POST"])
def identity_edit(request, identifiant):
    patient, redirect_response = _patient_access(request, identifiant, "patient.identity_edit")
    if redirect_response:
        return redirect_response
    form = PatientForm(request.POST or None, instance=patient)
    if request.method == "POST" and form.is_valid():
        changed = ", ".join(form.changed_data) or "aucun champ"
        patient = form.save(commit=False)
        patient.updated_by = request.user
        try:
            patient.save_versioned(request.POST.get("version"))
        except ConcurrentModificationError as exc:
            form.add_error(None, str(exc))
        else:
            _record_act(request, patient, A.MODIFICATION, "patient", patient, f"Champs modifiés : {changed}")
            messages.success(request, "Identité mise à jour.")
            return redirect("clinical:detail", identifiant=patient.identifiant)
    return render(request, "clinical/patient_form.html", {"form": form, "patient": patient, "version": patient.version})


@require("antecedent.write")
@require_http_methods(["GET", "POST"])
def antecedent_create(request, identifiant):
    patient, redirect_response = _patient_access(request, identifiant, "antecedent.write")
    if redirect_response:
        return redirect_response
    form = AntecedentForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        with atomic():
            item = form.save(commit=False)
            item.patient, item.auteur, item.site = patient, request.user, _site(request)
            item.save()
        _record_act(request, patient, A.CREATION, "antecedent", item, item.get_type_display())
        messages.success(request, "Antécédent ajouté.")
        return redirect(f"{reverse('clinical:detail', args=[identifiant])}?onglet=antecedents")
    return _form_page(request, form, "Ajouter un antécédent", patient, "Enregistrer")


@require("consultation.write")
@require_http_methods(["GET", "POST"])
def consultation_create(request, identifiant):
    patient, redirect_response = _patient_access(request, identifiant, "consultation.write")
    if redirect_response:
        return redirect_response
    form = ConsultationForm(request.POST or None, initial={"date_heure": _now()})
    if request.method == "POST" and form.is_valid():
        with atomic():
            consultation = form.save(commit=False)
            consultation.patient, consultation.medecin, consultation.site = patient, request.user, _site(request)
            consultation.full_clean()
            consultation.save()
            patient.touch(consultation.site, consultation.date_heure)
        _record_act(request, patient, A.CREATION, "consultation", consultation, consultation.motif)
        messages.success(request, "Consultation enregistrée.")
        return redirect("clinical:consultation_detail", pk=consultation.pk)
    return _form_page(
        request, form, "Nouvelle consultation", patient, "Enregistrer la consultation",
        subtitle=f"Médecin : {request.user.display_name} — Site : {_site(request).nom}",
    )


@require("medical.read")
def consultation_detail(request, pk):
    consultation = get_object_or_404(Consultation.objects.select_related("patient", "medecin", "site"), pk=pk)
    patient, redirect_response = _patient_access(request, consultation.patient.identifiant, "medical.read")
    if redirect_response:
        return redirect_response
    _record_act(request, patient, A.CONSULTATION, "consultation", consultation)
    return render(request, "clinical/consultation_detail.html", {
        "consultation": consultation, "patient": patient,
        "examens": consultation.examens.select_related("type_examen") if request.user.can("examen.read") else [],
        "prescriptions": consultation.prescriptions.all() if request.user.can("prescription.read") else [],
        "can_edit": request.user.can("consultation.write") and consultation.medecin_id == request.user.pk,
    })


@require("consultation.write")
@require_http_methods(["GET", "POST"])
def consultation_edit(request, pk):
    consultation = get_object_or_404(Consultation.objects.select_related("patient"), pk=pk)
    patient, redirect_response = _patient_access(request, consultation.patient.identifiant, "consultation.write")
    if redirect_response:
        return redirect_response
    if consultation.medecin_id != request.user.pk:
        deny(request, "consultation.write", object_type="consultation", object_id=pk, patient=patient,
             reason="Seul l'auteur d'une consultation peut la modifier.")
    form = ConsultationForm(request.POST or None, instance=consultation)
    if request.method == "POST" and form.is_valid():
        consultation = form.save(commit=False)
        try:
            consultation.full_clean()
            consultation.save_versioned(request.POST.get("version"))
        except ConcurrentModificationError as exc:
            form.add_error(None, str(exc))
        else:
            _record_act(request, patient, A.MODIFICATION, "consultation", consultation,
                        f"Champs modifiés : {', '.join(form.changed_data)}")
            messages.success(request, "Consultation modifiée.")
            return redirect("clinical:consultation_detail", pk=pk)
    return _form_page(request, form, "Modifier la consultation", patient, "Enregistrer",
                      extra={"version": consultation.version})


@require("examen.write")
@require_http_methods(["GET", "POST"])
def examen_create(request, identifiant):
    patient, redirect_response = _patient_access(request, identifiant, "examen.write")
    if redirect_response:
        return redirect_response
    form = ExamenForm(request.POST or None, patient=patient, initial={"consultation": request.GET.get("consultation")})
    if request.method == "POST" and form.is_valid():
        with atomic():
            examen = form.save(commit=False)
            examen.patient, examen.prescripteur, examen.site = patient, request.user, _site(request)
            examen.date_prescription = _now()
            examen.save()
            patient.touch(examen.site, examen.date_prescription)
        _record_act(request, patient, A.CREATION, "examen", examen, str(examen.type_examen))
        messages.success(request, "Examen prescrit.")
        return redirect(f"{reverse('clinical:detail', args=[identifiant])}?onglet=examens")
    return _form_page(request, form, "Prescrire un examen", patient, "Prescrire")


@require("examen.write")
@require_http_methods(["GET", "POST"])
def examen_result(request, pk):
    examen = get_object_or_404(Examen.objects.select_related("patient", "type_examen"), pk=pk)
    patient, redirect_response = _patient_access(request, examen.patient.identifiant, "examen.write")
    if redirect_response:
        return redirect_response
    if examen.statut == Examen.Statut.CLOTURE:
        messages.error(request, "Cet examen est clôturé : son résultat ne peut plus être modifié.")
        return redirect(f"{reverse('clinical:detail', args=[patient.identifiant])}?onglet=examens")
    initial = {} if examen.date_realisation else {"date_realisation": date.today(), "statut": Examen.Statut.REALISE}
    form = ExamenResultForm(request.POST or None, instance=examen, initial=initial)
    if request.method == "POST" and form.is_valid():
        examen = form.save(commit=False)
        examen.saisi_par = request.user
        try:
            examen.full_clean()
            examen.save_versioned(request.POST.get("version"))
        except ConcurrentModificationError as exc:
            form.add_error(None, str(exc))
        else:
            patient.touch(_site(request), datetime.combine(examen.date_realisation, time(12)))
            _record_act(request, patient, A.MODIFICATION, "examen", examen, f"Résultat saisi — {examen.get_statut_display()}")
            messages.success(request, "Résultat enregistré.")
            return redirect(f"{reverse('clinical:detail', args=[patient.identifiant])}?onglet=examens")
    return _form_page(request, form, f"Résultat : {examen.type_examen}", patient, "Enregistrer le résultat",
                      subtitle=f"Prescrit le {examen.date_prescription:%d/%m/%Y} — {examen.indication}",
                      extra={"version": examen.version})


@require("prescription.write")
@require_http_methods(["GET", "POST"])
def prescription_create(request, identifiant):
    patient, redirect_response = _patient_access(request, identifiant, "prescription.write")
    if redirect_response:
        return redirect_response
    form = PrescriptionForm(request.POST or None, patient=patient, initial={"consultation": request.GET.get("consultation")})
    if request.method == "POST" and form.is_valid():
        with atomic():
            prescription = form.save(commit=False)
            prescription.patient, prescription.prescripteur, prescription.site = patient, request.user, _site(request)
            prescription.date_prescription = _now()
            prescription.save()
            patient.touch(prescription.site, prescription.date_prescription)
        _record_act(request, patient, A.CREATION, "prescription", prescription, prescription.medicament)
        messages.success(request, "Prescription enregistrée.")
        return redirect(f"{reverse('clinical:detail', args=[identifiant])}?onglet=prescriptions")
    allergies = patient.antecedents.filter(type="allergie")
    return _form_page(request, form, "Nouvelle prescription", patient, "Prescrire",
                      subtitle=f"Prescripteur : {request.user.display_name}", extra={"allergies": allergies})


@require("prescription.execute")
@require_http_methods(["GET", "POST"])
def prescription_status(request, pk):
    prescription = get_object_or_404(Prescription.objects.select_related("patient"), pk=pk)
    patient, redirect_response = _patient_access(request, prescription.patient.identifiant, "prescription.execute")
    if redirect_response:
        return redirect_response
    if prescription.statut == Prescription.Statut.CLOTURE:
        messages.error(request, "Cette prescription est déjà clôturée.")
        return redirect(f"{reverse('clinical:detail', args=[patient.identifiant])}?onglet=prescriptions")
    form = PrescriptionStatusForm(request.POST or None, can_close=request.user.can("prescription.write"))
    if request.method == "POST" and form.is_valid():
        prescription.statut = form.cleaned_data["statut"]
        prescription.motif_cloture = form.cleaned_data["motif"]
        prescription.date_cloture = _now()
        prescription.cloture_par = request.user
        try:
            prescription.save_versioned(request.POST.get("version"))
        except ConcurrentModificationError as exc:
            form.add_error(None, str(exc))
        else:
            _record_act(request, patient, A.MODIFICATION, "prescription", prescription,
                        f"Statut : {prescription.get_statut_display()}")
            messages.success(request, "Statut de la prescription mis à jour.")
            return redirect(f"{reverse('clinical:detail', args=[patient.identifiant])}?onglet=prescriptions")
    return _form_page(request, form, f"Suivi : {prescription.medicament}", patient, "Mettre à jour",
                      subtitle=f"{prescription.posologie} — prescrit par {prescription.prescripteur}",
                      extra={"version": prescription.version})


@require("hospitalisation.write")
@require_http_methods(["GET", "POST"])
def hospitalisation_create(request, identifiant):
    patient, redirect_response = _patient_access(request, identifiant, "hospitalisation.write")
    if redirect_response:
        return redirect_response
    site = _site(request)
    form = HospitalisationForm(request.POST or None, site=site, user=request.user,
                               initial={"date_admission": _now(), "medecin_responsable": request.user.pk})
    if request.method == "POST" and form.is_valid():
        with atomic():
            Patient.objects.select_for_update().get(pk=patient.pk)
            active = Hospitalisation.objects.filter(statut=Hospitalisation.Statut.EN_COURS)
            if active.filter(patient=patient).exists():
                form.add_error(None, "Ce patient est déjà hospitalisé : enregistrez d'abord sa sortie.")
            elif active.filter(site=site).count() >= site.capacite_lits:
                form.add_error(None, f"Capacité atteinte : {site.capacite_lits} lits occupés sur le site {site.nom}.")
            elif active.filter(site=site, chambre=form.cleaned_data["chambre"], lit=form.cleaned_data["lit"]).exists():
                form.add_error("lit", "Ce lit est déjà occupé.")
            else:
                hospit = form.save(commit=False)
                hospit.patient, hospit.site = patient, site
                hospit.save()
                patient.touch(site, hospit.date_admission)
        if not form.errors:
            _record_act(request, patient, A.CREATION, "hospitalisation", hospit, f"Admission {hospit.service}")
            messages.success(request, "Admission enregistrée.")
            return redirect(f"{reverse('clinical:detail', args=[identifiant])}?onglet=hospitalisations")
    return _form_page(request, form, "Admission en hospitalisation", patient, "Admettre",
                      subtitle=f"Site : {site.nom} — capacité {site.capacite_lits} lits")


@require("hospitalisation.write")
@require_http_methods(["GET", "POST"])
def hospitalisation_discharge(request, pk):
    hospit = get_object_or_404(Hospitalisation.objects.select_related("patient"), pk=pk)
    patient, redirect_response = _patient_access(request, hospit.patient.identifiant, "hospitalisation.write")
    if redirect_response:
        return redirect_response
    if hospit.statut != Hospitalisation.Statut.EN_COURS:
        messages.error(request, "Ce séjour est déjà clôturé.")
        return redirect(f"{reverse('clinical:detail', args=[patient.identifiant])}?onglet=hospitalisations")
    form = SortieForm(request.POST or None, instance=hospit, initial={"date_sortie": _now()})
    if request.method == "POST" and form.is_valid():
        hospit = form.save(commit=False)
        hospit.statut = Hospitalisation.Statut.SORTIE
        try:
            hospit.save_versioned(request.POST.get("version"))
        except ConcurrentModificationError as exc:
            form.add_error(None, str(exc))
        else:
            patient.touch(hospit.site, hospit.date_sortie)
            _record_act(request, patient, A.MODIFICATION, "hospitalisation", hospit,
                        f"Sortie : {hospit.get_mode_sortie_display()}")
            messages.success(request, "Sortie enregistrée.")
            return redirect(f"{reverse('clinical:detail', args=[patient.identifiant])}?onglet=hospitalisations")
    return _form_page(request, form, "Sortie d'hospitalisation", patient, "Enregistrer la sortie",
                      subtitle=f"Admis le {hospit.date_admission:%d/%m/%Y %H:%M} — {hospit.service}",
                      extra={"version": hospit.version})


@require("soin.write")
@require_http_methods(["GET", "POST"])
def soin_create(request, identifiant):
    patient, redirect_response = _patient_access(request, identifiant, "soin.write")
    if redirect_response:
        return redirect_response
    initial = {"date_heure": _now(), "prescription": request.GET.get("prescription")}
    active = patient.hospitalisations.filter(statut=Hospitalisation.Statut.EN_COURS).first()
    if active:
        initial["hospitalisation"] = active.pk
    form = SoinForm(request.POST or None, patient=patient, initial=initial)
    if request.method == "POST" and form.is_valid():
        with atomic():
            soin = form.save(commit=False)
            soin.patient, soin.infirmier, soin.site = patient, request.user, _site(request)
            soin.save()
            patient.touch(soin.site, soin.date_heure)
        _record_act(request, patient, A.CREATION, "soin", soin, soin.get_type_soin_display())
        messages.success(request, "Soin enregistré.")
        return redirect(f"{reverse('clinical:detail', args=[identifiant])}?onglet=soins")
    return _form_page(request, form, "Saisir un soin infirmier", patient, "Enregistrer le soin",
                      subtitle=f"Infirmier : {request.user.display_name} — Site : {_site(request).nom}")


@require("activity.view")
def activity(request):
    site = _site(request)
    today = date.today()
    start = datetime.combine(today, time.min)
    end = start + timedelta(days=1)
    user = request.user
    context = {"site": site, "today": today}
    context["consultations"] = (
        Consultation.objects.filter(site=site, date_heure__gte=start, date_heure__lt=end)
        .select_related("patient", "medecin").order_by("-date_heure")
    )
    context["examens"] = (
        Examen.objects.filter(site=site, statut=Examen.Statut.EN_COURS)
        .select_related("patient", "type_examen", "prescripteur").order_by("date_prescription")[:50]
    )
    context["prescriptions"] = (
        Prescription.objects.filter(site=site, statut=Prescription.Statut.EN_COURS)
        .select_related("patient", "prescripteur").order_by("-date_prescription")[:50]
    )
    hospitalisations = list(
        Hospitalisation.objects.filter(site=site, statut=Hospitalisation.Statut.EN_COURS)
        .select_related("patient", "medecin_responsable").order_by("chambre", "lit")
    )
    context["hospitalisations"] = hospitalisations
    context["occupation"] = round(100 * len(hospitalisations) / site.capacite_lits) if site.capacite_lits else 0
    context["soins"] = (
        SoinInfirmier.objects.filter(site=site, date_heure__gte=start, date_heure__lt=end)
        .select_related("patient", "infirmier")
    )
    if user.role == Role.MEDECIN:
        context["mine"] = Consultation.objects.filter(medecin=user).select_related("patient", "site")[:8]
    log_event(request, A.CONSULTATION, object_type="activite", details=f"Listes de travail du site {site.code}")
    return render(request, "clinical/activity.html", context)


@require("patient.search")
def quick_search(request):
    value = request.GET.get("q", "").strip().upper()
    if value.startswith("SP-"):
        patient = Patient.objects.filter(identifiant=value).first()
        if patient:
            return redirect("clinical:detail", identifiant=patient.identifiant)
    if value:
        field = "identifiant" if value.startswith("SP-") else "nom"
        return redirect(f"{reverse('clinical:search')}?{field}={value}")
    return redirect("clinical:search")
