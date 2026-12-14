from datetime import date, datetime, timedelta

from django import forms
from django.db.models import Q

from apps.accounts.models import User
from apps.core.models import TypeExamen
from apps.core.roles import Role

from .models import Antecedent, Consultation, Examen, Hospitalisation, Patient, Prescription, SoinInfirmier

DATE_WIDGET = forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d")
DATETIME_WIDGET = forms.DateTimeInput(attrs={"type": "datetime-local"}, format="%Y-%m-%dT%H:%M")
DATETIME_FORMATS = ["%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M", "%Y-%m-%d %H:%M:%S"]
TEXTAREA = forms.Textarea(attrs={"rows": 3})


def not_in_future(value, label="La date"):
    if value and value > datetime.now() + timedelta(minutes=5):
        raise forms.ValidationError(f"{label} ne peut pas être dans le futur.")
    return value


class PatientSearchForm(forms.Form):
    identifiant = forms.CharField(label="Identifiant patient", max_length=12, required=False,
                                  widget=forms.TextInput(attrs={"placeholder": "SP-000124"}))
    nom = forms.CharField(label="Nom", max_length=80, required=False)
    prenom = forms.CharField(label="Prénom", max_length=80, required=False)
    date_naissance = forms.DateField(label="Date de naissance", required=False, widget=DATE_WIDGET)

    def clean(self):
        data = super().clean()
        if not any(data.get(f) for f in ("identifiant", "nom", "prenom", "date_naissance")):
            raise forms.ValidationError("Renseignez au moins un critère de recherche.")
        if data.get("prenom") and not (data.get("nom") or data.get("date_naissance") or data.get("identifiant")):
            raise forms.ValidationError("Le prénom seul est trop imprécis : ajoutez le nom ou la date de naissance.")
        if data.get("nom") and len(data["nom"].strip()) < 2:
            raise forms.ValidationError("Saisissez au moins deux lettres du nom.")
        return data


class PatientForm(forms.ModelForm):
    confirmer_homonyme = forms.BooleanField(
        label="Je confirme qu'il s'agit d'une personne différente du ou des dossiers existants", required=False
    )

    class Meta:
        model = Patient
        fields = [
            "nom", "prenom", "date_naissance", "sexe", "telephone", "email", "adresse", "ville", "profession",
            "contact_urgence_nom", "contact_urgence_telephone", "groupe_sanguin",
        ]
        widgets = {"date_naissance": DATE_WIDGET}

    def __init__(self, *args, creating=False, **kwargs):
        super().__init__(*args, **kwargs)
        if not creating:
            del self.fields["confirmer_homonyme"]

    def clean_nom(self):
        return " ".join(self.cleaned_data["nom"].split()).upper()

    def clean_prenom(self):
        return " ".join(self.cleaned_data["prenom"].split()).title()


class AccessJustificationForm(forms.Form):
    MOTIFS = [
        ("prise_en_charge", "Prise en charge en cours"),
        ("continuite", "Continuité des soins inter-sites"),
        ("urgence", "Urgence médicale"),
        ("suivi", "Suivi / résultat d'examen"),
        ("facturation", "Opération de facturation"),
        ("autre", "Autre motif (à préciser)"),
    ]
    motif = forms.ChoiceField(label="Motif d'accès", choices=MOTIFS)
    precision = forms.CharField(label="Précision", max_length=150, required=False)

    def __init__(self, *args, role=None, **kwargs):
        super().__init__(*args, **kwargs)
        if role == Role.CAISSIER:
            self.fields["motif"].choices = [c for c in self.MOTIFS if c[0] in ("facturation", "autre")]
        else:
            self.fields["motif"].choices = [c for c in self.MOTIFS if c[0] != "facturation"]

    def clean(self):
        data = super().clean()
        if data.get("motif") in ("autre", "urgence") and not data.get("precision", "").strip():
            self.add_error("precision", "Précisez le motif d'accès.")
        return data

    def label(self):
        motif = dict(self.MOTIFS)[self.cleaned_data["motif"]]
        precision = self.cleaned_data.get("precision", "").strip()
        return f"{motif} — {precision}" if precision else motif


class AntecedentForm(forms.ModelForm):
    class Meta:
        model = Antecedent
        fields = ["type", "libelle", "date_debut", "details"]
        widgets = {"date_debut": DATE_WIDGET, "details": TEXTAREA}

    def clean_date_debut(self):
        value = self.cleaned_data.get("date_debut")
        if value and value > date.today():
            raise forms.ValidationError("La date ne peut pas être future.")
        return value


class ConsultationForm(forms.ModelForm):
    date_heure = forms.DateTimeField(label="Date et heure", input_formats=DATETIME_FORMATS, widget=DATETIME_WIDGET)

    class Meta:
        model = Consultation
        fields = [
            "date_heure", "motif", "observations", "examen_clinique", "temperature", "tension_systolique",
            "tension_diastolique", "pouls", "poids", "diagnostic", "conclusion", "prochain_controle",
        ]
        widgets = {
            "observations": TEXTAREA, "examen_clinique": TEXTAREA, "conclusion": TEXTAREA,
            "prochain_controle": DATE_WIDGET,
        }

    def clean_date_heure(self):
        return not_in_future(self.cleaned_data["date_heure"], "La consultation")


class ExamenForm(forms.ModelForm):
    class Meta:
        model = Examen
        fields = ["type_examen", "indication", "consultation"]

    def __init__(self, *args, patient=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["type_examen"].queryset = TypeExamen.objects.filter(actif=True)
        self.fields["consultation"].queryset = patient.consultations.all() if patient else Consultation.objects.none()
        self.fields["consultation"].required = False
        self.fields["consultation"].label = "Consultation d'origine"


class ExamenResultForm(forms.ModelForm):
    class Meta:
        model = Examen
        fields = ["date_realisation", "resultat", "interpretation", "statut"]
        widgets = {"date_realisation": DATE_WIDGET, "resultat": TEXTAREA, "interpretation": TEXTAREA}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["statut"].choices = [c for c in Examen.Statut.choices if c[0] != Examen.Statut.EN_COURS]
        self.fields["resultat"].required = True
        self.fields["date_realisation"].required = True


class PrescriptionForm(forms.ModelForm):
    class Meta:
        model = Prescription
        fields = ["medicament", "posologie", "voie", "duree_jours", "instructions", "consultation"]
        widgets = {"instructions": TEXTAREA}

    def __init__(self, *args, patient=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["consultation"].queryset = patient.consultations.all() if patient else Consultation.objects.none()
        self.fields["consultation"].required = False
        self.fields["consultation"].label = "Consultation d'origine"


class PrescriptionStatusForm(forms.Form):
    statut = forms.ChoiceField(label="Nouveau statut", choices=[
        (Prescription.Statut.REALISE, "Réalisé"), (Prescription.Statut.CLOTURE, "Clôturé"),
    ])
    motif = forms.CharField(label="Commentaire / motif", max_length=200, required=False)

    def __init__(self, *args, can_close=False, **kwargs):
        super().__init__(*args, **kwargs)
        if not can_close:
            self.fields["statut"].choices = [(Prescription.Statut.REALISE, "Réalisé")]

    def clean(self):
        data = super().clean()
        if data.get("statut") == Prescription.Statut.CLOTURE and not data.get("motif", "").strip():
            self.add_error("motif", "Indiquez le motif de clôture.")
        return data


class HospitalisationForm(forms.ModelForm):
    date_admission = forms.DateTimeField(label="Date d'admission", input_formats=DATETIME_FORMATS, widget=DATETIME_WIDGET)

    class Meta:
        model = Hospitalisation
        fields = ["date_admission", "service", "chambre", "lit", "medecin_responsable", "motif"]

    def __init__(self, *args, site=None, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        qs = User.objects.filter(role=Role.MEDECIN, is_active=True)
        if site is not None:
            qs = qs.filter(Q(site=site) | Q(pk=getattr(user, "pk", None)))
        self.fields["medecin_responsable"].queryset = qs
        self.fields["medecin_responsable"].label = "Médecin responsable"

    def clean_date_admission(self):
        return not_in_future(self.cleaned_data["date_admission"], "L'admission")


class SortieForm(forms.ModelForm):
    date_sortie = forms.DateTimeField(label="Date de sortie", input_formats=DATETIME_FORMATS, widget=DATETIME_WIDGET)

    class Meta:
        model = Hospitalisation
        fields = ["date_sortie", "mode_sortie", "compte_rendu_sortie"]
        widgets = {"compte_rendu_sortie": forms.Textarea(attrs={"rows": 5})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["mode_sortie"].required = True
        self.fields["compte_rendu_sortie"].required = True

    def clean_date_sortie(self):
        value = not_in_future(self.cleaned_data["date_sortie"], "La sortie")
        if value and value < self.instance.date_admission:
            raise forms.ValidationError("La sortie ne peut pas précéder l'admission.")
        return value


class SoinForm(forms.ModelForm):
    date_heure = forms.DateTimeField(label="Date et heure", input_formats=DATETIME_FORMATS, widget=DATETIME_WIDGET)

    class Meta:
        model = SoinInfirmier
        fields = [
            "date_heure", "type_soin", "description", "prescription", "hospitalisation", "temperature",
            "tension_systolique", "tension_diastolique", "pouls", "saturation", "observations",
        ]
        widgets = {"observations": TEXTAREA}

    def __init__(self, *args, patient=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["prescription"].queryset = patient.prescriptions.filter(statut=Prescription.Statut.EN_COURS)
        self.fields["prescription"].label = "Prescription administrée"
        self.fields["hospitalisation"].queryset = patient.hospitalisations.filter(statut=Hospitalisation.Statut.EN_COURS)
        self.fields["hospitalisation"].label = "Séjour en cours"

    def clean_date_heure(self):
        return not_in_future(self.cleaned_data["date_heure"], "Le soin")

    def clean(self):
        data = super().clean()
        if data.get("type_soin") == SoinInfirmier.Type.ADMINISTRATION and not data.get("prescription"):
            self.add_error("prescription", "Une administration de traitement doit se rattacher à une prescription.")
        sys_, dia = data.get("tension_systolique"), data.get("tension_diastolique")
        if sys_ and dia and dia >= sys_:
            self.add_error("tension_diastolique", "Doit être inférieure à la systolique.")
        return data
