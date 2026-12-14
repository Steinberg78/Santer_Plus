from django.core.validators import RegexValidator
from django.db import models, transaction


class ConcurrentModificationError(Exception):
    pass


class VersionedModel(models.Model):
    version = models.PositiveIntegerField(default=1, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        abstract = True

    def save_versioned(self, expected_version, update_fields=None):
        model = type(self)
        with transaction.atomic(using=model.objects.db):
            current = model.objects.select_for_update().only("version").get(pk=self.pk)
            if int(expected_version) != current.version:
                raise ConcurrentModificationError(
                    "Cet enregistrement a été modifié par un autre utilisateur depuis son ouverture. "
                    "Rechargez la page pour consulter la dernière version avant de modifier."
                )
            self.version = current.version + 1
            if update_fields is not None:
                update_fields = list(update_fields) + ["version", "updated_at"]
            self.save(update_fields=update_fields)


class Site(models.Model):
    code = models.CharField(
        "code", max_length=10, unique=True,
        validators=[RegexValidator(r"^[A-Z]{2,10}$", "Code en majuscules (2 à 10 lettres).")],
    )
    nom = models.CharField("nom du site", max_length=120, unique=True)
    ville = models.CharField(max_length=80)
    adresse = models.CharField(max_length=200, blank=True)
    telephone = models.CharField("téléphone", max_length=30, blank=True)
    capacite_lits = models.PositiveIntegerField("capacité en lits", default=0)
    actif = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "site"
        ordering = ["nom"]

    def __str__(self):
        return self.nom


class TypeExamen(models.Model):
    class Categorie(models.TextChoices):
        BIOLOGIE = "biologie", "Biologie"
        IMAGERIE = "imagerie", "Imagerie"
        FONCTIONNEL = "fonctionnel", "Exploration fonctionnelle"
        AUTRE = "autre", "Autre"

    code = models.CharField(max_length=20, unique=True)
    libelle = models.CharField("libellé", max_length=150, unique=True)
    categorie = models.CharField("catégorie", max_length=20, choices=Categorie.choices)
    actif = models.BooleanField(default=True)

    class Meta:
        db_table = "type_examen"
        ordering = ["categorie", "libelle"]

    def __str__(self):
        return self.libelle
