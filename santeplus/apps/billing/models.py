from django.conf import settings
from django.core.validators import MinValueValidator
from django.db import models
from django.db.models import F, Q

from apps.clinical.models import Patient
from apps.core.models import Site, VersionedModel

USER = settings.AUTH_USER_MODEL


class Prestation(models.Model):
    class Categorie(models.TextChoices):
        CONSULTATION = "consultation", "Consultation"
        EXAMEN = "examen", "Examen"
        HOSPITALISATION = "hospitalisation", "Hospitalisation"
        SOIN = "soin", "Soins"
        PHARMACIE = "pharmacie", "Pharmacie"
        AUTRE = "autre", "Autre"

    code = models.CharField(max_length=20, unique=True)
    libelle = models.CharField("libellé", max_length=150)
    categorie = models.CharField("catégorie", max_length=20, choices=Categorie.choices)
    tarif = models.PositiveIntegerField("tarif (FCFA)")
    actif = models.BooleanField(default=True)

    class Meta:
        db_table = "prestation"
        ordering = ["categorie", "libelle"]

    def __str__(self):
        return f"{self.libelle} — {self.tarif:,} FCFA".replace(",", " ")


class Facture(VersionedModel):
    class Statut(models.TextChoices):
        EMISE = "emise", "Émise"
        PARTIELLE = "partielle", "Partiellement payée"
        PAYEE = "payee", "Payée"
        ANNULEE = "annulee", "Annulée"

    numero = models.CharField("numéro", max_length=24, unique=True, null=True, editable=False)
    patient = models.ForeignKey(Patient, on_delete=models.PROTECT, related_name="factures")
    site = models.ForeignKey(Site, on_delete=models.PROTECT, related_name="factures")
    caissier = models.ForeignKey(USER, on_delete=models.PROTECT, related_name="factures")
    date_emission = models.DateTimeField("date d'émission", db_index=True)
    statut = models.CharField(max_length=10, choices=Statut.choices, default=Statut.EMISE, db_index=True)
    montant_total = models.PositiveIntegerField("montant total (FCFA)", default=0)
    montant_paye = models.PositiveIntegerField("montant payé (FCFA)", default=0)
    motif_annulation = models.CharField(max_length=200, blank=True)

    class Meta:
        db_table = "facture"
        ordering = ["-date_emission"]
        constraints = [
            models.CheckConstraint(condition=Q(montant_paye__lte=F("montant_total")), name="chk_facture_paiement_borne"),
        ]

    def __str__(self):
        return self.numero or "Facture"

    @property
    def reste_a_payer(self):
        return max(self.montant_total - self.montant_paye, 0)

    def assign_numero(self):
        self.numero = f"FAC-{self.site.code}-{self.date_emission:%Y}-{self.pk:06d}"
        self.save(update_fields=["numero"])

    def recompute(self):
        self.montant_total = sum(l.montant for l in self.lignes.all())
        self.montant_paye = sum(p.montant for p in self.paiements.all())
        if self.statut != self.Statut.ANNULEE:
            if self.montant_paye == 0:
                self.statut = self.Statut.EMISE
            elif self.montant_paye < self.montant_total:
                self.statut = self.Statut.PARTIELLE
            else:
                self.statut = self.Statut.PAYEE


class LigneFacture(models.Model):
    facture = models.ForeignKey(Facture, on_delete=models.PROTECT, related_name="lignes")
    prestation = models.ForeignKey(Prestation, on_delete=models.PROTECT)
    libelle = models.CharField("libellé", max_length=150)
    quantite = models.PositiveSmallIntegerField("quantité", validators=[MinValueValidator(1)])
    prix_unitaire = models.PositiveIntegerField("prix unitaire (FCFA)")
    montant = models.PositiveIntegerField()

    class Meta:
        db_table = "ligne_facture"
        ordering = ["id"]
        constraints = [models.CheckConstraint(condition=Q(quantite__gte=1), name="chk_ligne_quantite_positive")]

    def __str__(self):
        return self.libelle


class Paiement(models.Model):
    class Mode(models.TextChoices):
        ESPECES = "especes", "Espèces"
        MOBILE = "mobile_money", "Mobile Money"
        CARTE = "carte", "Carte bancaire"
        ASSURANCE = "assurance", "Prise en charge assurance"
        VIREMENT = "virement", "Virement"

    facture = models.ForeignKey(Facture, on_delete=models.PROTECT, related_name="paiements")
    montant = models.PositiveIntegerField("montant (FCFA)", validators=[MinValueValidator(1)])
    mode = models.CharField(max_length=15, choices=Mode.choices)
    reference = models.CharField("référence", max_length=60, blank=True)
    date_paiement = models.DateTimeField(db_index=True)
    caissier = models.ForeignKey(USER, on_delete=models.PROTECT, related_name="paiements")
    site = models.ForeignKey(Site, on_delete=models.PROTECT, related_name="paiements")

    class Meta:
        db_table = "paiement"
        ordering = ["-date_paiement"]
        constraints = [models.CheckConstraint(condition=Q(montant__gt=0), name="chk_paiement_positif")]

    def __str__(self):
        return f"{self.montant} FCFA — {self.get_mode_display()}"
