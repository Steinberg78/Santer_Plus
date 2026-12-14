from datetime import time

from django.db import models


class ReplicationJournal(models.Model):
    class Operation(models.TextChoices):
        INSERT = "I", "Insertion"
        UPDATE = "U", "Mise à jour"
        DELETE = "D", "Suppression"

    class Statut(models.TextChoices):
        PENDING = "pending", "En attente"
        APPLIED = "applied", "Appliqué"
        SUPERSEDED = "superseded", "Remplacé (conflit résolu)"

    seq = models.BigAutoField(primary_key=True)
    model_label = models.CharField(max_length=100)
    object_pk = models.CharField(max_length=64)
    operation = models.CharField(max_length=1, choices=Operation.choices)
    payload = models.TextField()
    origin = models.CharField(max_length=10)
    created_at = models.DateTimeField(db_index=True)
    status = models.CharField(max_length=12, choices=Statut.choices, default=Statut.PENDING)
    applied_at = models.DateTimeField(null=True, blank=True)
    attempts = models.PositiveSmallIntegerField(default=0)
    last_error = models.TextField(blank=True)

    class Meta:
        db_table = "replication_journal"
        ordering = ["seq"]
        indexes = [models.Index(fields=["status", "seq"], name="idx_journal_status_seq")]


class OpsEvent(models.Model):
    class Level(models.TextChoices):
        INFO = "info", "Information"
        WARNING = "warning", "Avertissement"
        ERROR = "error", "Erreur"

    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    level = models.CharField(max_length=10, choices=Level.choices, default=Level.INFO)
    category = models.CharField(max_length=30)
    message = models.TextField()
    actor = models.CharField(max_length=150, blank=True)

    class Meta:
        db_table = "ops_evenement"
        ordering = ["-created_at", "-id"]


class BackupSchedule(models.Model):
    enabled = models.BooleanField("planification active", default=True)
    full_time = models.TimeField("heure de la sauvegarde complète quotidienne", default=time(2, 0))
    incremental_interval_minutes = models.PositiveIntegerField(
        "intervalle des sauvegardes incrémentales (minutes)", default=15
    )
    retention_days = models.PositiveIntegerField("durée de rétention (jours)", default=30)
    last_full_run = models.DateTimeField(null=True, blank=True)
    last_incremental_run = models.DateTimeField(null=True, blank=True)
    updated_by = models.CharField(max_length=150, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "ops_planification_sauvegarde"

    @classmethod
    def load(cls):
        obj, _ = cls.objects.get_or_create(pk=1)
        return obj


class BackupRecord(models.Model):
    class Kind(models.TextChoices):
        FULL = "full", "Complète"
        INCREMENTAL = "incremental", "Incrémentale"
        RESTORE_TEST = "restore_test", "Test de restauration"
        PITR = "pitr", "Restauration à une date"

    class Status(models.TextChoices):
        RUNNING = "running", "En cours"
        SUCCESS = "success", "Réussie"
        FAILED = "failed", "Échec"
        PURGED = "purged", "Purgée (rétention)"

    kind = models.CharField(max_length=15, choices=Kind.choices)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.RUNNING)
    started_at = models.DateTimeField()
    finished_at = models.DateTimeField(null=True, blank=True)
    duration_seconds = models.FloatField(null=True, blank=True)
    database = models.CharField(max_length=64, blank=True)
    file_path = models.CharField(max_length=500, blank=True)
    size_bytes = models.BigIntegerField(null=True, blank=True)
    sha256 = models.CharField(max_length=64, blank=True)
    encrypted = models.BooleanField(default=True)
    row_counts = models.JSONField(default=dict, blank=True)
    node = models.CharField(max_length=20, blank=True)
    gtid_set = models.TextField(blank=True)
    binlog_files = models.JSONField(default=list, blank=True)
    target_time = models.DateTimeField(null=True, blank=True)
    seq_from = models.BigIntegerField(null=True, blank=True)
    seq_to = models.BigIntegerField(null=True, blank=True)
    source = models.ForeignKey("self", null=True, blank=True, on_delete=models.SET_NULL, related_name="restore_tests")
    scheduled = models.BooleanField(default=False)
    triggered_by = models.CharField(max_length=150, blank=True)
    message = models.TextField(blank=True)

    class Meta:
        db_table = "ops_sauvegarde"
        ordering = ["-started_at", "-id"]

    @property
    def total_rows(self):
        return sum(self.row_counts.values()) if self.row_counts else 0


class FailoverTest(models.Model):
    class Status(models.TextChoices):
        PREPARED = "prepared", "Préparé"
        OUTAGE = "outage", "Primaire arrêté"
        PROMOTED = "promoted", "Réplique promue"
        VERIFIED = "verified", "Contrôles effectués"
        REOPENED = "reopened", "Service rouvert"
        COMPLETED = "completed", "Terminé (retour à la normale)"
        CANCELLED = "cancelled", "Annulé"

    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PREPARED)
    started_by = models.CharField(max_length=150)
    started_at = models.DateTimeField()
    initial_state = models.JSONField(default=dict)
    outage_at = models.DateTimeField(null=True, blank=True)
    primary_counts_at_outage = models.JSONField(default=dict)
    pending_at_outage = models.PositiveIntegerField(default=0)
    pending_seqs = models.JSONField(default=list)
    oldest_pending_at = models.DateTimeField(null=True, blank=True)
    promoted_at = models.DateTimeField(null=True, blank=True)
    replica_counts_at_promotion = models.JSONField(default=dict)
    audit_spool_flushed = models.PositiveIntegerField(default=0)
    rights_check = models.JSONField(default=list)
    rights_checked_at = models.DateTimeField(null=True, blank=True)
    data_check = models.JSONField(default=list)
    data_checked_at = models.DateTimeField(null=True, blank=True)
    reopened_at = models.DateTimeField(null=True, blank=True)
    rto_seconds = models.FloatField(null=True, blank=True)
    rpo_seconds = models.FloatField(null=True, blank=True)
    lost_transactions = models.PositiveIntegerField(null=True, blank=True)
    failback_at = models.DateTimeField(null=True, blank=True)
    failback_report = models.JSONField(default=dict)
    notes = models.TextField(blank=True)

    class Meta:
        db_table = "ops_test_bascule"
        ordering = ["-started_at"]

    @property
    def step(self):
        order = [
            self.Status.PREPARED, self.Status.OUTAGE, self.Status.PROMOTED,
            self.Status.VERIFIED, self.Status.REOPENED, self.Status.COMPLETED,
        ]
        return order.index(self.status) + 1 if self.status in order else 0

    @property
    def is_open(self):
        return self.status not in (self.Status.COMPLETED, self.Status.CANCELLED)
