from datetime import date

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.db.models import Q

from apps.core.models import Site, TypeExamen, VersionedModel

USER = settings.AUTH_USER_MODEL


class Patient(VersionedModel):
    class Sexe(models.TextChoices):
        F = "F", "Féminin"
        M = "M", "Masculin"

    class GroupeSanguin(models.TextChoices):
        A_POS = "A+", "A+"
        A_NEG = "A-", "A-"
        B_POS = "B+", "B+"
        B_NEG = "B-", "B-"
        AB_POS = "AB+", "AB+"
        AB_NEG = "AB-", "AB-"
        O_POS = "O+", "O+"
        O_NEG = "O-", "O-"

    identifiant = models.CharField(max_length=12, unique=True, null=True, editable=False)
    nom = models.CharField(max_length=80)
    prenom = models.CharField("prénom", max_length=80)
    date_naissance = models.DateField("date de naissance")
    sexe = models.CharField(max_length=1, choices=Sexe.choices)
    telephone = models.CharField("téléphone", max_length=30, blank=True)
    email = models.EmailField(blank=True)
    adresse = models.CharField(max_length=200, blank=True)
    ville = models.CharField(max_length=80, blank=True)
    profession = models.CharField(max_length=100, blank=True)
    contact_urgence_nom = models.CharField("personne à prévenir", max_length=120, blank=True)
    contact_urgence_telephone = models.CharField("téléphone de la personne à prévenir", max_length=30, blank=True)
    groupe_sanguin = models.CharField("groupe sanguin", max_length=3, choices=GroupeSanguin.choices, blank=True)
    site_creation = models.ForeignKey(Site, on_delete=models.PROTECT, related_name="patients_crees")
    created_by = models.ForeignKey(USER, on_delete=models.PROTECT, related_name="patients_crees")
    updated_by = models.ForeignKey(USER, on_delete=models.PROTECT, null=True, blank=True, related_name="+")
    dernier_site = models.ForeignKey(Site, on_delete=models.PROTECT, null=True, blank=True, related_name="+")
    date_dernier_acte = models.DateTimeField(null=True, blank=True)
    actif = models.BooleanField(default=True)

    class Meta:
        db_table = "patient"
        ordering = ["nom", "prenom"]
        indexes = [
            models.Index(fields=["nom", "prenom"], name="idx_patient_nom"),
            models.Index(fields=["date_naissance"], name="idx_patient_naissance"),
        ]

    def __str__(self):
        return f"{self.identifiant} — {self.nom_complet}"

    @property
    def nom_complet(self):
        return f"{self.nom.upper()} {self.prenom}"

    @property
    def initials(self):
        return f"{self.prenom[:1]}{self.nom[:1]}".upper()

    @property
    def age(self):
        today = date.today()
        born = self.date_naissance
        return today.year - born.year - ((today.month, today.day) < (born.month, born.day))

    def clean(self):
        if self.date_naissance and self.date_naissance > date.today():
            raise ValidationError({"date_naissance": "La date de naissance ne peut pas être dans le futur."})
        if self.date_naissance and self.date_naissance.year < 1900:
            raise ValidationError({"date_naissance": "Date de naissance invalide."})

    def assign_identifiant(self):
        self.identifiant = f"SP-{self.pk:06d}"
        self.save(update_fields=["identifiant"])

    def touch(self, site, when):
        if self.date_dernier_acte is None or when >= self.date_dernier_acte:
            self.dernier_site = site
            self.date_dernier_acte = when
            self.save(update_fields=["dernier_site", "date_dernier_acte"])


class Antecedent(models.Model):
    class Type(models.TextChoices):
        MEDICAL = "medical", "Médical"
        CHIRURGICAL = "chirurgical", "Chirurgical"
        FAMILIAL = "familial", "Familial"
        ALLERGIE = "allergie", "Allergie"
        TRAITEMENT = "traitement", "Traitement au long cours"

    patient = models.ForeignKey(Patient, on_delete=models.PROTECT, related_name="antecedents")
    type = models.CharField(max_length=20, choices=Type.choices)
    libelle = models.CharField("libellé", max_length=200)
    details = models.TextField("précisions", blank=True)
    date_debut = models.DateField("date de survenue", null=True, blank=True)
    auteur = models.ForeignKey(USER, on_delete=models.PROTECT, related_name="+")
    site = models.ForeignKey(Site, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "antecedent"
        ordering = ["type", "-date_debut"]

    def __str__(self):
        return self.libelle


class Consultation(VersionedModel):
    patient = models.ForeignKey(Patient, on_delete=models.PROTECT, related_name="consultations")
    medecin = models.ForeignKey(USER, on_delete=models.PROTECT, related_name="consultations")
    site = models.ForeignKey(Site, on_delete=models.PROTECT, related_name="consultations")
    date_heure = models.DateTimeField("date et heure", db_index=True)
    motif = models.CharField(max_length=200)
    observations = models.TextField(blank=True)
    examen_clinique = models.TextField("examen clinique", blank=True)
    temperature = models.DecimalField(
        "température (°C)", max_digits=4, decimal_places=1, null=True, blank=True,
        validators=[MinValueValidator(30), MaxValueValidator(45)],
    )
    tension_systolique = models.PositiveSmallIntegerField(
        "TA systolique (mmHg)", null=True, blank=True, validators=[MinValueValidator(50), MaxValueValidator(260)]
    )
    tension_diastolique = models.PositiveSmallIntegerField(
        "TA diastolique (mmHg)", null=True, blank=True, validators=[MinValueValidator(30), MaxValueValidator(160)]
    )
    pouls = models.PositiveSmallIntegerField(
        "pouls (bpm)", null=True, blank=True, validators=[MinValueValidator(20), MaxValueValidator(250)]
    )
    poids = models.DecimalField(
        "poids (kg)", max_digits=5, decimal_places=1, null=True, blank=True,
        validators=[MinValueValidator(0.5), MaxValueValidator(350)],
    )
    diagnostic = models.CharField(max_length=200, blank=True, db_index=True)
    conclusion = models.TextField("conclusion et conduite à tenir")
    prochain_controle = models.DateField("prochain contrôle", null=True, blank=True)

    class Meta:
        db_table = "consultation"
        ordering = ["-date_heure"]
        indexes = [models.Index(fields=["patient", "-date_heure"], name="idx_consult_patient")]

    def __str__(self):
        return f"Consultation du {self.date_heure:%d/%m/%Y} — {self.motif}"

    def clean(self):
        if self.tension_systolique and self.tension_diastolique and self.tension_diastolique >= self.tension_systolique:
            raise ValidationError("La tension diastolique doit être inférieure à la tension systolique.")
        if self.prochain_controle and self.date_heure and self.prochain_controle <= self.date_heure.date():
            raise ValidationError({"prochain_controle": "Le prochain contrôle doit être postérieur à la consultation."})


class Examen(VersionedModel):
    class Statut(models.TextChoices):
        EN_COURS = "en_cours", "En cours"
        REALISE = "realise", "Réalisé"
        CLOTURE = "cloture", "Clôturé"

    patient = models.ForeignKey(Patient, on_delete=models.PROTECT, related_name="examens")
    consultation = models.ForeignKey(Consultation, on_delete=models.PROTECT, null=True, blank=True, related_name="examens")
    type_examen = models.ForeignKey(TypeExamen, verbose_name="type d'examen", on_delete=models.PROTECT)
    indication = models.CharField(max_length=200, blank=True)
    prescripteur = models.ForeignKey(USER, on_delete=models.PROTECT, related_name="examens_prescrits")
    site = models.ForeignKey(Site, on_delete=models.PROTECT, related_name="examens")
    date_prescription = models.DateTimeField(db_index=True)
    date_realisation = models.DateField("date de réalisation", null=True, blank=True)
    resultat = models.TextField("résultat", blank=True)
    interpretation = models.TextField("interprétation", blank=True)
    saisi_par = models.ForeignKey(USER, on_delete=models.PROTECT, null=True, blank=True, related_name="+")
    statut = models.CharField(max_length=10, choices=Statut.choices, default=Statut.EN_COURS, db_index=True)

    class Meta:
        db_table = "examen"
        ordering = ["-date_prescription"]
        constraints = [
            models.CheckConstraint(
                condition=Q(statut="en_cours") | Q(date_realisation__isnull=False),
                name="chk_examen_realisation_datee",
            ),
        ]

    def __str__(self):
        return f"{self.type_examen} ({self.get_statut_display()})"

    def clean(self):
        if self.statut != self.Statut.EN_COURS:
            if not self.date_realisation:
                raise ValidationError({"date_realisation": "La date de réalisation est obligatoire."})
            if not self.resultat.strip():
                raise ValidationError({"resultat": "Le résultat est obligatoire pour un examen réalisé."})
        if self.date_realisation:
            if self.date_prescription and self.date_realisation < self.date_prescription.date():
                raise ValidationError({"date_realisation": "La réalisation ne peut précéder la prescription."})
            if self.date_realisation > date.today():
                raise ValidationError({"date_realisation": "La date de réalisation ne peut pas être future."})


class Prescription(VersionedModel):
    class Statut(models.TextChoices):
        EN_COURS = "en_cours", "En cours"
        REALISE = "realise", "Réalisé"
        CLOTURE = "cloture", "Clôturé"

    class Voie(models.TextChoices):
        ORALE = "orale", "Orale"
        IV = "iv", "Intraveineuse"
        IM = "im", "Intramusculaire"
        SC = "sc", "Sous-cutanée"
        CUTANEE = "cutanee", "Cutanée"
        AUTRE = "autre", "Autre"

    patient = models.ForeignKey(Patient, on_delete=models.PROTECT, related_name="prescriptions")
    consultation = models.ForeignKey(
        Consultation, on_delete=models.PROTECT, null=True, blank=True, related_name="prescriptions"
    )
    prescripteur = models.ForeignKey(USER, on_delete=models.PROTECT, related_name="prescriptions")
    site = models.ForeignKey(Site, on_delete=models.PROTECT, related_name="prescriptions")
    date_prescription = models.DateTimeField(db_index=True)
    medicament = models.CharField("médicament / acte", max_length=200)
    posologie = models.CharField(max_length=200)
    voie = models.CharField("voie d'administration", max_length=10, choices=Voie.choices, default=Voie.ORALE)
    duree_jours = models.PositiveSmallIntegerField(
        "durée (jours)", validators=[MinValueValidator(1), MaxValueValidator(365)]
    )
    instructions = models.TextField(blank=True)
    statut = models.CharField(max_length=10, choices=Statut.choices, default=Statut.EN_COURS, db_index=True)
    date_cloture = models.DateTimeField(null=True, blank=True)
    cloture_par = models.ForeignKey(USER, on_delete=models.PROTECT, null=True, blank=True, related_name="+")
    motif_cloture = models.CharField(max_length=200, blank=True)

    class Meta:
        db_table = "prescription"
        ordering = ["-date_prescription"]

    def __str__(self):
        return f"{self.medicament} — {self.posologie}"


class Hospitalisation(VersionedModel):
    class Statut(models.TextChoices):
        EN_COURS = "en_cours", "En cours"
        SORTIE = "sortie", "Sortie"

    class ModeSortie(models.TextChoices):
        DOMICILE = "domicile", "Retour à domicile"
        TRANSFERT = "transfert", "Transfert vers un autre établissement"
        CONTRE_AVIS = "contre_avis", "Sortie contre avis médical"
        DECES = "deces", "Décès"

    patient = models.ForeignKey(Patient, on_delete=models.PROTECT, related_name="hospitalisations")
    site = models.ForeignKey(Site, on_delete=models.PROTECT, related_name="hospitalisations")
    service = models.CharField(max_length=80)
    chambre = models.CharField(max_length=20)
    lit = models.CharField(max_length=10)
    medecin_responsable = models.ForeignKey(USER, on_delete=models.PROTECT, related_name="hospitalisations")
    date_admission = models.DateTimeField("date d'admission", db_index=True)
    date_sortie = models.DateTimeField("date de sortie", null=True, blank=True)
    motif = models.CharField("motif d'admission", max_length=200)
    statut = models.CharField(max_length=10, choices=Statut.choices, default=Statut.EN_COURS, db_index=True)
    mode_sortie = models.CharField("mode de sortie", max_length=15, choices=ModeSortie.choices, blank=True)
    compte_rendu_sortie = models.TextField("compte rendu de sortie", blank=True)

    class Meta:
        db_table = "hospitalisation"
        ordering = ["-date_admission"]
        constraints = [
            models.CheckConstraint(
                condition=Q(date_sortie__isnull=True) | Q(date_sortie__gte=models.F("date_admission")),
                name="chk_hospit_dates_coherentes",
            ),
            models.CheckConstraint(
                condition=Q(statut="en_cours", date_sortie__isnull=True) | Q(statut="sortie", date_sortie__isnull=False),
                name="chk_hospit_statut_sortie",
            ),
        ]

    def __str__(self):
        return f"Hospitalisation {self.service} du {self.date_admission:%d/%m/%Y}"

    @property
    def duree_jours(self):
        from django.utils import timezone

        end = self.date_sortie or timezone.now()
        return max((end.date() - self.date_admission.date()).days, 0) + (0 if self.date_sortie else 1)


class SoinInfirmier(models.Model):
    class Type(models.TextChoices):
        ADMINISTRATION = "administration", "Administration de traitement"
        CONSTANTES = "constantes", "Prise de constantes"
        PANSEMENT = "pansement", "Pansement"
        INJECTION = "injection", "Injection / perfusion"
        PRELEVEMENT = "prelevement", "Prélèvement"
        SURVEILLANCE = "surveillance", "Surveillance"
        AUTRE = "autre", "Autre soin"

    patient = models.ForeignKey(Patient, on_delete=models.PROTECT, related_name="soins")
    hospitalisation = models.ForeignKey(
        Hospitalisation, on_delete=models.PROTECT, null=True, blank=True, related_name="soins"
    )
    prescription = models.ForeignKey(Prescription, on_delete=models.PROTECT, null=True, blank=True, related_name="soins")
    infirmier = models.ForeignKey(USER, on_delete=models.PROTECT, related_name="soins")
    site = models.ForeignKey(Site, on_delete=models.PROTECT, related_name="soins")
    date_heure = models.DateTimeField("date et heure", db_index=True)
    type_soin = models.CharField("type de soin", max_length=20, choices=Type.choices)
    description = models.CharField(max_length=200)
    temperature = models.DecimalField(
        "température (°C)", max_digits=4, decimal_places=1, null=True, blank=True,
        validators=[MinValueValidator(30), MaxValueValidator(45)],
    )
    tension_systolique = models.PositiveSmallIntegerField(
        "TA systolique", null=True, blank=True, validators=[MinValueValidator(50), MaxValueValidator(260)]
    )
    tension_diastolique = models.PositiveSmallIntegerField(
        "TA diastolique", null=True, blank=True, validators=[MinValueValidator(30), MaxValueValidator(160)]
    )
    pouls = models.PositiveSmallIntegerField(
        null=True, blank=True, validators=[MinValueValidator(20), MaxValueValidator(250)]
    )
    saturation = models.PositiveSmallIntegerField(
        "SpO2 (%)", null=True, blank=True, validators=[MinValueValidator(50), MaxValueValidator(100)]
    )
    observations = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "soin_infirmier"
        ordering = ["-date_heure"]

    def __str__(self):
        return f"{self.get_type_soin_display()} — {self.date_heure:%d/%m/%Y %H:%M}"
