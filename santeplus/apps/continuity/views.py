from datetime import datetime, timedelta

from django import forms
from django.conf import settings
from django.contrib import messages
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from apps.audit.models import AuditEvent
from apps.audit.services import log_event, spool_size
from apps.core.access import require

from . import backups, failover
from .cluster import PRIMARY, cluster
from .models import BackupRecord, BackupSchedule, FailoverTest, OpsEvent
from .replication import apply_pending, consistency_check, rebuild_replica, replication_status

A = AuditEvent.Action


class ScheduleForm(forms.ModelForm):
    class Meta:
        model = BackupSchedule
        fields = ["enabled", "full_time", "incremental_interval_minutes", "retention_days"]
        widgets = {"full_time": forms.TimeInput(attrs={"type": "time"}, format="%H:%M")}

    def clean_incremental_interval_minutes(self):
        value = self.cleaned_data["incremental_interval_minutes"]
        if value < 1 or value > 15:
            raise forms.ValidationError("Pour respecter le RPO de 15 minutes, choisissez entre 1 et 15 minutes.")
        return value


def _log(request, details, ok=True):
    log_event(request, A.CONTINUITE, object_type="continuite", details=details,
              resultat=AuditEvent.Resultat.SUCCES if ok else AuditEvent.Resultat.ECHEC)


STEPS = [
    (1, "Relever l'état de la réplication", "Dernier point synchronisé, file d'attente et volumétrie des deux instances.", None, "prepare", "Démarrer le test"),
    (2, "Simuler l'arrêt de l'instance primaire", "Le primaire devient injoignable pour l'application ; la réplique sert en lecture seule.", "prepared", "simulate_outage", "Arrêter le primaire"),
    (3, "Basculer vers la réplique", "Promotion contrôlée : la réplique accepte les écritures, le journal d'audit en attente y est versé.", "outage", "promote", "Promouvoir la réplique"),
    (4, "Vérifier l'accès et les droits des profils", "Comptes par rôle, écriture autorisée, déclencheurs d'audit et vues restreintes présents.", "promoted", "verify", "Lancer les contrôles"),
    (5, "Comparer données attendues et disponibles", "Volumétrie du primaire à l'arrêt contre volumétrie de la réplique promue.", "promoted", None, ""),
    (6, "Mesurer le temps de rétablissement (RTO)", "Durée entre l'arrêt et la réouverture du service.", "verified", "reopen", "Rouvrir le service"),
    (7, "Mesurer les données non répliquées (RPO)", "Fenêtre de changements perdus si le primaire était détruit.", "verified", None, ""),
    (8, "Documenter et revenir à la normale", "Rapatriement des saisies, résolution des conflits, contrôle de cohérence.", "reopened", "failback", "Rétablir le primaire"),
]
ORDER = ["prepared", "outage", "promoted", "verified", "reopened", "completed"]


NATIVE_STEP_TEXT = {
    2: ("Arrêter brutalement le nœud A", "Le processus mysqld du primaire est tué (panne réelle) ; le nœud B sert en lecture seule.", "Provoquer la panne"),
    3: ("Promouvoir le nœud B", "STOP REPLICA, RESET REPLICA ALL, levée de super_read_only ; le journal d'audit en attente y est versé.", "Promouvoir le nœud B"),
    7: ("Mesurer les données non répliquées (RPO)", "Transactions GTID du nœud A absentes du nœud B et âge de la plus ancienne.", ""),
    8: ("Revenir à la normale", "Redémarrage du nœud A, réintégration des transactions orphelines, rattrapage GTID puis inversion des rôles.", "Rétablir le nœud A"),
}


def wizard(test):
    reached = ORDER.index(test.status) if test else -1
    steps = []
    for number, title, text, requires, action, label in STEPS:
        if settings.NATIVE_REPLICATION and number in NATIVE_STEP_TEXT:
            title, text, native_label = NATIVE_STEP_TEXT[number]
            label = native_label or label
        needed = ORDER.index(requires) if requires else -1
        done = reached > needed
        current = (reached == needed) and not done
        steps.append({"n": number, "title": title, "text": text, "done": done, "current": current,
                      "action": action if current else None, "label": label})
    return steps


@require("continuity.manage")
def dashboard(request):
    status = replication_status()
    test = failover.current_test()
    schedule = BackupSchedule.load()
    last_full = BackupRecord.objects.filter(kind=BackupRecord.Kind.FULL).first()
    last_restore = BackupRecord.objects.filter(kind=BackupRecord.Kind.RESTORE_TEST).first()
    return render(request, "continuity/dashboard.html", {
        "status": status,
        "test": test,
        "steps": wizard(test),
        "tests": FailoverTest.objects.all()[:10],
        "schedule_form": ScheduleForm(instance=schedule),
        "schedule": schedule,
        "backups": BackupRecord.objects.select_related("source")[:25],
        "last_full": last_full,
        "last_restore": last_restore,
        "events": OpsEvent.objects.all()[:15],
        "consistency": request.session.pop("sp_consistency", None),
        "spool": spool_size(),
        "rpo_target": settings.RPO_TARGET_SECONDS,
        "rto_target": settings.RTO_TARGET_SECONDS,
        "lag_alert_seconds": settings.REPLICATION_LAG_ALERT_SECONDS,
        "native": settings.NATIVE_REPLICATION,
        "data_root": settings.MYSQL_DATA_ROOT,
        "pitr_form": PitrForm(initial={"target_time": datetime.now().replace(microsecond=0) - timedelta(minutes=5)}),
        "sandbox": next((n for n in (status.get("native") or {}).get("nodes", []) if n["name"] == "sandbox"), None),
        "pitr_records": BackupRecord.objects.filter(kind=BackupRecord.Kind.PITR)[:5],
    })


@require("continuity.manage")
def test_detail(request, pk):
    test = get_object_or_404(FailoverTest, pk=pk)
    return render(request, "continuity/test_detail.html", {
        "test": test, "rpo_target": settings.RPO_TARGET_SECONDS, "rto_target": settings.RTO_TARGET_SECONDS,
    })


@require("continuity.manage")
@require_POST
def sync_now(request):
    if settings.NATIVE_REPLICATION and cluster.mode == "normal":
        from . import native

        native.resume_replication()
        messages.success(request, "Fils de réplication (IO/SQL) du nœud réplique relancés.")
        _log(request, "Relance des fils de réplication natifs")
        return redirect("continuity:dashboard")
    if cluster.mode != "normal":
        messages.error(request, "La synchronisation primaire → réplique n'est possible qu'en fonctionnement normal.")
    else:
        result = apply_pending(source=PRIMARY, limit=100000, actor=request.user.username)
        if result["error"]:
            messages.error(request, result["error"])
        else:
            messages.success(request, f"{result['applied']} changement(s) appliqué(s) sur la réplique.")
        _log(request, f"Synchronisation manuelle : {result['applied']} changement(s)", ok=not result["error"])
    return redirect("continuity:dashboard")


@require("continuity.manage")
@require_POST
def check_consistency(request):
    if cluster.mode != "normal":
        messages.error(request, "Contrôle de cohérence disponible uniquement lorsque les deux instances sont en ligne.")
        return redirect("continuity:dashboard")
    result = consistency_check()
    request.session["sp_consistency"] = {
        "ok": result["ok"], "checked_at": result["checked_at"].strftime("%d/%m/%Y %H:%M:%S"), "tables": result["tables"],
    }
    _log(request, f"Contrôle de cohérence : {'identique' if result['ok'] else 'écarts détectés'}", ok=result["ok"])
    return redirect("continuity:dashboard")


@require("continuity.manage")
@require_POST
def rebuild(request):
    if cluster.mode != "normal":
        messages.error(request, "Reconstruction possible uniquement en fonctionnement normal.")
    else:
        rebuild_replica(actor=request.user.username)
        messages.success(request, "Réplique reconstruite depuis le primaire.")
        _log(request, "Reconstruction complète de la réplique")
    return redirect("continuity:dashboard")


FAILOVER_ACTIONS = {
    "simulate_outage": (failover.simulate_outage, "Étape 2 — arrêt simulé de l'instance primaire"),
    "promote": (failover.promote, "Étape 3 — promotion de la réplique"),
    "verify": (failover.verify, "Étapes 4 et 5 — contrôle des droits et des données"),
    "reopen": (failover.reopen, "Étapes 6 et 7 — réouverture du service, RTO/RPO mesurés"),
    "cancel": (failover.cancel, "Annulation du test"),
}


@require("continuity.manage")
@require_POST
def failover_action(request, action):
    try:
        if action == "prepare":
            test = failover.prepare(request.user.username)
            label = "Étape 1 — relevé de l'état de réplication"
        elif action == "failback":
            test = failover.current_test()
            if test is None:
                raise failover.FailoverError("Aucun test en cours.")
            test = failover.failback(test, request.user.username, request.POST.get("notes", "")[:2000])
            label = "Étape 8 — retour à la normale et resynchronisation"
        elif action in FAILOVER_ACTIONS:
            test = failover.current_test()
            if test is None:
                raise failover.FailoverError("Aucun test en cours.")
            handler, label = FAILOVER_ACTIONS[action]
            if settings.NATIVE_REPLICATION and action == "simulate_outage":
                label = "Étape 2 — arrêt brutal du nœud A (processus mysqld)"
            test = handler(test, request.user.username)
        else:
            raise failover.FailoverError("Action inconnue.")
    except failover.FailoverError as exc:
        messages.error(request, str(exc))
        return redirect("continuity:dashboard")
    _log(request, f"Test de bascule #{test.pk} : {label}")
    messages.success(request, label)
    return redirect("continuity:dashboard")


@require("continuity.manage")
@require_POST
def backup_now(request, kind):
    if kind == "full":
        record = backups.run_full_backup(actor=request.user.username)
    elif kind == "incremental":
        record = backups.run_incremental_backup(actor=request.user.username)
    else:
        raise Http404
    ok = record.status == BackupRecord.Status.SUCCESS
    (messages.success if ok else messages.error)(request, f"{record.get_kind_display()} : {record.message}")
    _log(request, f"Sauvegarde {record.get_kind_display()} #{record.pk} : {record.get_status_display()}", ok=ok)
    return redirect("continuity:dashboard")


@require("continuity.manage")
@require_POST
def backup_verify(request, pk):
    record = get_object_or_404(BackupRecord, pk=pk)
    try:
        size = backups.verify_backup(record)
    except backups.BackupError as exc:
        messages.error(request, f"Sauvegarde #{pk} : {exc}")
        _log(request, f"Vérification sauvegarde #{pk} en échec : {exc}", ok=False)
    else:
        messages.success(request, f"Sauvegarde #{pk} intègre : empreinte conforme, déchiffrement OK ({size:,} octets).".replace(",", " "))
        _log(request, f"Vérification sauvegarde #{pk} : intègre")
    return redirect("continuity:dashboard")


@require("continuity.manage")
@require_POST
def backup_restore_test(request, pk):
    source = get_object_or_404(BackupRecord, pk=pk)
    try:
        record = backups.restore_test(source, request.user.username)
    except backups.BackupError as exc:
        messages.error(request, str(exc))
        return redirect("continuity:dashboard")
    ok = record.status == BackupRecord.Status.SUCCESS
    (messages.success if ok else messages.error)(request, f"Test de restauration #{record.pk} : {record.message}")
    _log(request, f"Test de restauration de la sauvegarde #{pk} : {record.get_status_display()}", ok=ok)
    return redirect("continuity:dashboard")


@require("continuity.manage")
@require_POST
def schedule_update(request):
    schedule = BackupSchedule.load()
    form = ScheduleForm(request.POST, instance=schedule)
    if form.is_valid():
        schedule = form.save(commit=False)
        schedule.updated_by = request.user.username
        schedule.save()
        messages.success(request, "Planification des sauvegardes mise à jour.")
        _log(request, f"Planification : complète {schedule.full_time:%H:%M}, incrémentale {schedule.incremental_interval_minutes} min, "
                      f"rétention {schedule.retention_days} j")
    else:
        for errors in form.errors.values():
            for error in errors:
                messages.error(request, error)
    return redirect("continuity:dashboard")


class PitrForm(forms.Form):
    target_time = forms.DateTimeField(
        label="Date et heure cible", input_formats=["%Y-%m-%dT%H:%M", "%Y-%m-%dT%H:%M:%S"],
        widget=forms.DateTimeInput(attrs={"type": "datetime-local", "step": "1"}, format="%Y-%m-%dT%H:%M:%S"),
    )


@require("continuity.manage")
@require_POST
def pitr(request):
    form = PitrForm(request.POST)
    if not form.is_valid():
        messages.error(request, "Date cible invalide.")
        return redirect("continuity:dashboard")
    target = form.cleaned_data["target_time"]
    try:
        record = backups.point_in_time_restore(target, request.user.username)
    except backups.BackupError as exc:
        messages.error(request, str(exc))
        return redirect("continuity:dashboard")
    ok = record.status == BackupRecord.Status.SUCCESS
    (messages.success if ok else messages.error)(request, f"Restauration à une date #{record.pk} : {record.message}")
    _log(request, f"Restauration à la date {target:%d/%m/%Y %H:%M:%S} : {record.get_status_display()}", ok=ok)
    return redirect("continuity:dashboard")


@require("continuity.manage")
@require_POST
def sandbox_stop(request):
    from . import nodes

    if settings.NATIVE_REPLICATION and nodes.is_initialized("sandbox"):
        nodes.stop("sandbox")
        messages.success(request, "Bac à sable de restauration arrêté.")
        _log(request, "Arrêt du bac à sable de restauration")
    return redirect("continuity:dashboard")
