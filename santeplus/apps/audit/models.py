import hashlib
import json

from django.conf import settings
from django.db import models


class AuditEvent(models.Model):
    class Action(models.TextChoices):
        CONNEXION = "connexion", "Connexion"
        ECHEC_CONNEXION = "echec_connexion", "Échec de connexion"
        VERROUILLAGE = "verrouillage", "Verrouillage de compte"
        DECONNEXION = "deconnexion", "Déconnexion"
        RECHERCHE = "recherche", "Recherche"
        CONSULTATION = "consultation", "Consultation"
        CREATION = "creation", "Création"
        MODIFICATION = "modification", "Modification"
        EXPORT = "export", "Export"
        REFUS = "refus", "Accès refusé"
        ADMINISTRATION = "administration", "Administration"
        CONTINUITE = "continuite", "Continuité de service"

    class Resultat(models.TextChoices):
        SUCCES = "succes", "Autorisé"
        REFUS = "refus", "Refusé"
        ECHEC = "echec", "Échec"

    horodatage = models.DateTimeField(db_index=True)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="audit_events"
    )
    username = models.CharField("utilisateur", max_length=150)
    role = models.CharField(max_length=20, blank=True)
    site_code = models.CharField("site", max_length=10, blank=True)
    action = models.CharField(max_length=20, choices=Action.choices, db_index=True)
    object_type = models.CharField("objet", max_length=40, blank=True)
    object_id = models.CharField("identifiant objet", max_length=40, blank=True)
    patient_identifiant = models.CharField("patient", max_length=12, blank=True, db_index=True)
    resultat = models.CharField("résultat", max_length=10, choices=Resultat.choices, default=Resultat.SUCCES)
    motif = models.CharField("motif d'accès", max_length=200, blank=True)
    details = models.TextField(blank=True)
    ip = models.GenericIPAddressField(null=True, blank=True)
    user_agent = models.CharField(max_length=255, blank=True)
    prev_hash = models.CharField(max_length=64)
    hash = models.CharField(max_length=64, unique=True)

    class Meta:
        db_table = "audit_evenement"
        ordering = ["-horodatage", "-id"]
        indexes = [models.Index(fields=["username", "horodatage"]), models.Index(fields=["object_type", "horodatage"])]

    HASHED_FIELDS = (
        "horodatage", "username", "role", "site_code", "action", "object_type", "object_id",
        "patient_identifiant", "resultat", "motif", "details", "ip",
    )

    def compute_hash(self):
        payload = {f: getattr(self, f) for f in self.HASHED_FIELDS}
        payload["horodatage"] = self.horodatage.strftime("%Y-%m-%dT%H:%M:%S.%f")
        payload["ip"] = payload["ip"] or ""
        raw = self.prev_hash + json.dumps(payload, sort_keys=True, ensure_ascii=False)
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()

    def save(self, *args, **kwargs):
        if self.pk and not kwargs.get("force_insert"):
            raise PermissionError("Le journal d'audit est en ajout seul : aucune modification n'est permise.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise PermissionError("Le journal d'audit est protégé : aucune suppression n'est permise.")

    def __str__(self):
        return f"{self.horodatage:%d/%m/%Y %H:%M} {self.username} {self.get_action_display()}"
