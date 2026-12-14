import json
import logging
import threading
from datetime import date, datetime, time

from django.apps import apps
from django.conf import settings
from django.core.serializers import python as python_serializer
from django.core.serializers.json import DjangoJSONEncoder
from django.db import connections, transaction
from django.db.models import F, Min

from .cluster import OPS, PRIMARY, REPLICA, cluster, is_applying, primary_access, replication_context
from .models import OpsEvent, ReplicationJournal

logger = logging.getLogger("santeplus.replication")
REPLICATED_APPS = ("core", "accounts", "clinical", "billing", "audit")
replication_lock = threading.RLock()


class ExactEncoder(DjangoJSONEncoder):
    def default(self, o):
        if isinstance(o, datetime):
            return o.isoformat()
        if isinstance(o, (date, time)):
            return o.isoformat()
        return super().default(o)


def is_replicated(model):
    return model._meta.app_label in REPLICATED_APPS and not model._meta.abstract and model._meta.managed


def replicated_models():
    return [m for m in apps.get_models() if is_replicated(m)]


def serialize_instance(instance):
    data = python_serializer.Serializer().serialize([instance])[0]
    return json.dumps(data, cls=ExactEncoder, ensure_ascii=False)


def record_change(sender, instance, operation, using):
    if settings.NATIVE_REPLICATION or is_applying() or using not in (PRIMARY, REPLICA) or not is_replicated(sender):
        return
    if operation == ReplicationJournal.Operation.DELETE:
        payload = json.dumps({"model": sender._meta.label_lower, "pk": str(instance.pk)})
    else:
        fresh = sender._base_manager.using(using).filter(pk=instance.pk).first() or instance
        payload = serialize_instance(fresh)
    ReplicationJournal.objects.using(using).create(
        model_label=sender._meta.label_lower,
        object_pk=str(instance.pk),
        operation=operation,
        payload=payload,
        origin=using,
        created_at=datetime.now(),
    )


def on_post_save(sender, instance, created, raw, using, **kwargs):
    if raw:
        return
    record_change(sender, instance, "I" if created else "U", using)


def on_post_delete(sender, instance, using, **kwargs):
    record_change(sender, instance, "D", using)


def apply_entry(entry, target):
    model = apps.get_model(entry.model_label)
    manager = model._base_manager.using(target)
    if entry.operation == ReplicationJournal.Operation.DELETE:
        manager.filter(pk=entry.object_pk).delete()
        return
    data = json.loads(entry.payload)
    exists = manager.filter(pk=data["pk"]).exists()
    for obj in python_serializer.Deserializer([data], using=target):
        obj.save(using=target, force_insert=not exists, force_update=exists)


def apply_pending(source=PRIMARY, target=REPLICA, limit=1000, actor="worker"):
    result = {"applied": 0, "error": None, "source": source, "target": target}
    if settings.NATIVE_REPLICATION:
        return result
    with replication_lock, replication_context(applying=True, writer=True, allow_primary=True):
        entries = list(
            ReplicationJournal.objects.using(source)
            .filter(status=ReplicationJournal.Statut.PENDING)
            .order_by("seq")[:limit]
        )
        for entry in entries:
            try:
                with transaction.atomic(using=target):
                    apply_entry(entry, target)
            except Exception as exc:
                message = f"Échec d'application de l'entrée #{entry.seq} ({entry.model_label} {entry.object_pk}) : {exc}"
                ReplicationJournal.objects.using(source).filter(seq=entry.seq).update(
                    attempts=F("attempts") + 1, last_error=str(exc)[:4000]
                )
                if entry.attempts == 0:
                    OpsEvent.objects.using(OPS).create(
                        level=OpsEvent.Level.ERROR, category="replication", message=message, actor=actor
                    )
                logger.error(message)
                result["error"] = message
                break
            ReplicationJournal.objects.using(source).filter(seq=entry.seq).update(
                status=ReplicationJournal.Statut.APPLIED, applied_at=datetime.now(), last_error=""
            )
            result["applied"] += 1
    return result


def journal_status(alias):
    qs = ReplicationJournal.objects.using(alias)
    pending = qs.filter(status=ReplicationJournal.Statut.PENDING)
    agg = pending.aggregate(oldest=Min("created_at"))
    last_applied = qs.filter(status=ReplicationJournal.Statut.APPLIED).order_by("-seq").first()
    last_error = pending.exclude(last_error="").order_by("seq").first()
    oldest = agg["oldest"]
    return {
        "pending": pending.count(),
        "oldest_pending_at": oldest,
        "lag_seconds": (datetime.now() - oldest).total_seconds() if oldest else 0.0,
        "last_applied_seq": last_applied.seq if last_applied else None,
        "last_applied_at": last_applied.applied_at if last_applied else None,
        "last_seq": qs.order_by("-seq").values_list("seq", flat=True).first(),
        "error": last_error.last_error if last_error else "",
        "error_seq": last_error.seq if last_error else None,
    }


def replication_status():
    state = cluster.snapshot()
    if settings.NATIVE_REPLICATION:
        return native_replication_status(state)
    status = {"state": state, "primary": None, "replica_reachable": ping(REPLICA), "native": None}
    if state["mode"] == "normal":
        status["primary_reachable"] = ping(PRIMARY)
        if status["primary_reachable"]:
            status["primary"] = journal_status(PRIMARY)
    else:
        status["primary_reachable"] = state["primary_up"] and ping(PRIMARY)
    if state["mode"] in ("failover", "resync") and status["replica_reachable"]:
        status["replica"] = journal_status(REPLICA)
    lag = status["primary"]["lag_seconds"] if status["primary"] else 0
    status["lag_alert"] = lag > settings.REPLICATION_LAG_ALERT_SECONDS
    return status


def native_replication_status(state):
    from . import native

    info = native.status()
    lag = info["lag_seconds"]
    status = {
        "state": state, "native": info, "primary": None, "replica": None,
        "primary_reachable": state["primary_up"] and ping(PRIMARY),
        "replica_reachable": ping(REPLICA),
    }
    if state["mode"] == "normal":
        status["primary"] = {
            "pending": info["missing"], "lag_seconds": float(lag or 0), "last_applied_seq": None,
            "last_applied_at": None, "error": info["error"], "error_seq": None,
        }
    status["lag_alert"] = (lag or 0) > settings.REPLICATION_LAG_ALERT_SECONDS or (
        state["mode"] == "normal" and not info["threads_ok"]
    )
    return status


def ping(alias):
    if alias == PRIMARY and not cluster.primary_up:
        return False
    try:
        with primary_access(), connections[alias].cursor() as cursor:
            cursor.execute("SELECT 1")
            return True
    except Exception:
        return False


def table_names():
    return [m._meta.db_table for m in replicated_models()]


def table_counts(alias):
    counts = {}
    with primary_access(), connections[alias].cursor() as cursor:
        for table in table_names():
            cursor.execute(f"SELECT COUNT(*) FROM `{table}`")
            counts[table] = cursor.fetchone()[0]
    return counts


def consistency_check():
    rows = []
    with primary_access():
        with connections[PRIMARY].cursor() as p_cur, connections[REPLICA].cursor() as r_cur:
            for table in table_names():
                p_cur.execute(f"SELECT COUNT(*) FROM `{table}`")
                r_cur.execute(f"SELECT COUNT(*) FROM `{table}`")
                p_count, r_count = p_cur.fetchone()[0], r_cur.fetchone()[0]
                p_cur.execute(f"CHECKSUM TABLE `{table}`")
                r_cur.execute(f"CHECKSUM TABLE `{table}`")
                p_sum, r_sum = p_cur.fetchone()[1], r_cur.fetchone()[1]
                rows.append({
                    "table": table, "primary": p_count, "replica": r_count, "checksum_primary": p_sum,
                    "checksum_replica": r_sum, "identical": p_count == r_count and p_sum == r_sum,
                })
    return {"tables": rows, "ok": all(r["identical"] for r in rows), "checked_at": datetime.now()}


def purge_applied(alias, keep_days=7):
    from datetime import timedelta

    limit = datetime.now() - timedelta(days=keep_days)
    with primary_access():
        deleted, _ = (
            ReplicationJournal.objects.using(alias)
            .filter(status__in=[ReplicationJournal.Statut.APPLIED, ReplicationJournal.Statut.SUPERSEDED], applied_at__lt=limit)
            .delete()
        )
    return deleted


def rebuild_replica(actor="admin"):
    if settings.NATIVE_REPLICATION:
        from . import native

        with replication_lock:
            native.rebuild_replica(actor)
        OpsEvent.objects.using(OPS).create(
            category="replication", message="Nœud réplique reconstruit depuis le primaire (sauvegarde GTID).", actor=actor
        )
        return
    with replication_lock, replication_context(applying=True, writer=True, allow_primary=True):
        tables = table_names()
        replica = connections[REPLICA]
        primary_db = settings.DATABASES[PRIMARY]["NAME"]
        max_seq = ReplicationJournal.objects.using(PRIMARY).order_by("-seq").values_list("seq", flat=True).first() or 0
        with replica.cursor() as cursor:
            cursor.execute("SET FOREIGN_KEY_CHECKS=0")
            try:
                for table in tables:
                    cursor.execute(f"TRUNCATE TABLE `{table}`")
                    cursor.execute(f"INSERT INTO `{table}` SELECT * FROM `{primary_db}`.`{table}`")
            finally:
                cursor.execute("SET FOREIGN_KEY_CHECKS=1")
        ReplicationJournal.objects.using(PRIMARY).filter(status=ReplicationJournal.Statut.PENDING, seq__lte=max_seq).update(
            status=ReplicationJournal.Statut.APPLIED, applied_at=datetime.now()
        )
    OpsEvent.objects.using(OPS).create(
        category="replication", message="Réplique reconstruite intégralement depuis le primaire.", actor=actor
    )
