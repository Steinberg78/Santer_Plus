from datetime import datetime

from django.conf import settings
from django.db import connections, transaction
from django.db.models import Min

from apps.core.roles import CAPABILITIES, Role

from .cluster import OPS, PRIMARY, REPLICA, cluster, primary_access, replication_context
from .models import FailoverTest, OpsEvent, ReplicationJournal
from .replication import apply_pending, consistency_check, journal_status, replication_lock, table_counts


class FailoverError(Exception):
    pass


def _event(message, actor, level=OpsEvent.Level.INFO):
    OpsEvent.objects.using(OPS).create(level=level, category="bascule", message=message, actor=actor)


def current_test():
    return FailoverTest.objects.exclude(
        status__in=[FailoverTest.Status.COMPLETED, FailoverTest.Status.CANCELLED]
    ).first()


def _require(test, *statuses):
    if test.status not in statuses:
        raise FailoverError("Cette étape n'est pas disponible dans l'état actuel du test.")


def prepare(actor):
    if cluster.mode != "normal":
        raise FailoverError("Le cluster doit être en fonctionnement normal pour démarrer un test.")
    if current_test():
        raise FailoverError("Un test de bascule est déjà en cours.")
    if settings.NATIVE_REPLICATION:
        initial = _native_snapshot()
        test = FailoverTest.objects.create(started_by=actor, started_at=datetime.now(), initial_state=initial)
        _event(f"Test de bascule #{test.pk} préparé : {initial['missing']} transaction(s) en attente sur le nœud B.", actor)
        return test
    status = journal_status(PRIMARY)
    initial = {
        "last_applied_seq": status["last_applied_seq"],
        "last_applied_at": status["last_applied_at"].isoformat() if status["last_applied_at"] else None,
        "pending": status["pending"],
        "lag_seconds": round(status["lag_seconds"], 2),
        "primary_counts": table_counts(PRIMARY),
        "replica_counts": table_counts(REPLICA),
    }
    test = FailoverTest.objects.create(started_by=actor, started_at=datetime.now(), initial_state=initial)
    _event(f"Test de bascule #{test.pk} préparé : dernier point synchronisé #{status['last_applied_seq']}.", actor)
    return test


def _native_snapshot():
    from . import native, nodes

    info = native.status()
    a_gtid = nodes.gtid_executed(native.PRIMARY_NODE)
    b_gtid = nodes.gtid_executed(native.REPLICA_NODE)
    return {
        "native": True, "primary_gtid": a_gtid, "replica_gtid": b_gtid, "missing": info["missing"],
        "pending": info["missing"], "lag_seconds": info["lag_seconds"] or 0, "last_applied_seq": b_gtid,
        "threads_ok": info["threads_ok"], "primary_counts": table_counts(PRIMARY), "replica_counts": table_counts(REPLICA),
    }


def _native_outage(test):
    from . import native, nodes

    outage_at = datetime.now()
    cluster.mark_primary_down(test_id=test.pk)
    with primary_access():
        test.primary_counts_at_outage = table_counts(PRIMARY)
        a_gtid = nodes.gtid_executed(native.PRIMARY_NODE)
    pending = nodes.gtid_subtract(native.REPLICA_NODE, a_gtid, nodes.gtid_executed(native.REPLICA_NODE))
    oldest = native.oldest_transaction_time(pending)
    connections[PRIMARY].close()
    pid = native.crash_primary()
    replica = native.settle_replica()
    b_gtid = nodes.gtid_executed(native.REPLICA_NODE)
    missing = nodes.gtid_subtract(native.REPLICA_NODE, a_gtid, b_gtid)
    lost = nodes.gtid_count(missing)
    test.initial_state = {**test.initial_state, "outage": {
        "killed_pid": pid, "primary_gtid": a_gtid, "replica_gtid": b_gtid, "missing_gtids": missing,
    }}
    test.outage_at = outage_at
    test.pending_at_outage = lost
    test.lost_transactions = lost
    test.oldest_pending_at = oldest if lost else None
    test.rpo_seconds = round(max((outage_at - oldest).total_seconds(), 0), 2) if lost and oldest else 0.0
    test.initial_state["outage"]["replica_threads"] = f"IO={replica.get('io_running')} SQL={replica.get('sql_running')}"
    return pid


def simulate_outage(test, actor):
    _require(test, FailoverTest.Status.PREPARED)
    if settings.NATIVE_REPLICATION:
        with replication_lock:
            pid = _native_outage(test)
        test.status = FailoverTest.Status.OUTAGE
        test.save()
        _event(f"Panne réelle du nœud A : processus mysqld {pid} arrêté brutalement (test #{test.pk}). "
               f"{test.lost_transactions} transaction(s) non répliquée(s).", actor, OpsEvent.Level.WARNING)
        return test
    with replication_lock:
        outage_at = datetime.now()
        cluster.mark_primary_down(test_id=test.pk)
        with primary_access():
            pending = ReplicationJournal.objects.using(PRIMARY).filter(status=ReplicationJournal.Statut.PENDING)
            oldest = pending.aggregate(oldest=Min("created_at"))["oldest"]
            test.pending_seqs = list(pending.values_list("seq", flat=True)[:5000])
            test.pending_at_outage = len(test.pending_seqs)
            test.oldest_pending_at = oldest
            test.primary_counts_at_outage = table_counts(PRIMARY)
        connections[PRIMARY].close()
    test.outage_at = outage_at
    test.rpo_seconds = round((outage_at - oldest).total_seconds(), 2) if oldest else 0.0
    test.lost_transactions = test.pending_at_outage
    test.status = FailoverTest.Status.OUTAGE
    test.save()
    _event(
        f"Arrêt simulé de l'instance primaire (test #{test.pk}). {test.pending_at_outage} changement(s) non répliqué(s).",
        actor, OpsEvent.Level.WARNING,
    )
    return test


def promote(test, actor):
    _require(test, FailoverTest.Status.OUTAGE)
    from apps.audit.services import flush_spool

    if settings.NATIVE_REPLICATION:
        from . import native

        native.promote_replica()
    cluster.promote_replica()
    connections[REPLICA].close()
    test.promoted_at = datetime.now()
    test.replica_counts_at_promotion = table_counts(REPLICA)
    test.audit_spool_flushed = flush_spool(using=REPLICA)
    test.status = FailoverTest.Status.PROMOTED
    test.save()
    _event(f"Réplique promue en instance active (test #{test.pk}).", actor, OpsEvent.Level.WARNING)
    return test


def verify(test, actor):
    _require(test, FailoverTest.Status.PROMOTED)
    from apps.accounts.models import User

    checks = []
    for role in Role:
        count = User.objects.using(REPLICA).filter(role=role, is_active=True).count()
        caps = sorted(code for code, (roles, _) in CAPABILITIES.items() if role in roles)
        checks.append({
            "label": f"Comptes actifs « {role.label} » disponibles sur la réplique",
            "ok": count > 0,
            "detail": f"{count} compte(s), {len(caps)} habilitation(s) applicative(s)",
        })
    try:
        with transaction.atomic(using=REPLICA):
            with connections[REPLICA].cursor() as cursor:
                cursor.execute("CREATE TEMPORARY TABLE IF NOT EXISTS sp_write_probe (id INT)")
                cursor.execute("INSERT INTO sp_write_probe VALUES (1)")
                cursor.execute("DROP TEMPORARY TABLE sp_write_probe")
            transaction.set_rollback(True, using=REPLICA)
        checks.append({"label": "Écriture autorisée sur l'instance promue", "ok": True, "detail": "Transaction de test annulée"})
    except Exception as exc:
        checks.append({"label": "Écriture autorisée sur l'instance promue", "ok": False, "detail": str(exc)})
    with connections[REPLICA].cursor() as cursor:
        cursor.execute(
            "SELECT COUNT(*) FROM information_schema.TRIGGERS WHERE TRIGGER_SCHEMA = DATABASE() "
            "AND EVENT_OBJECT_TABLE = 'audit_evenement'"
        )
        triggers = cursor.fetchone()[0]
        cursor.execute(
            "SELECT COUNT(*) FROM information_schema.VIEWS WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME LIKE 'v\\_%%'"
        )
        views = cursor.fetchone()[0]
    checks.append({"label": "Protection du journal d'audit (déclencheurs)", "ok": triggers >= 2, "detail": f"{triggers} déclencheur(s)"})
    checks.append({"label": "Vues restreintes présentes", "ok": views > 0, "detail": f"{views} vue(s)"})
    test.rights_check = checks
    test.rights_checked_at = datetime.now()

    expected = test.primary_counts_at_outage
    available = test.replica_counts_at_promotion
    test.data_check = [
        {"table": t, "expected": expected.get(t, 0), "available": available.get(t, 0),
         "missing": max(expected.get(t, 0) - available.get(t, 0), 0)}
        for t in sorted(expected)
    ]
    test.data_checked_at = datetime.now()
    test.status = FailoverTest.Status.VERIFIED
    test.save()
    _event(f"Contrôles des droits et des données effectués (test #{test.pk}).", actor)
    return test


def reopen(test, actor):
    _require(test, FailoverTest.Status.VERIFIED)
    test.reopened_at = datetime.now()
    test.rto_seconds = round((test.reopened_at - test.outage_at).total_seconds(), 2)
    test.status = FailoverTest.Status.REOPENED
    test.save()
    _event(f"Service rouvert sur la réplique : RTO observé {test.rto_seconds:.0f} s (test #{test.pk}).", actor)
    return test


def failback(test, actor, notes=""):
    _require(test, FailoverTest.Status.REOPENED)
    report = {}
    if settings.NATIVE_REPLICATION:
        return _native_failback(test, actor, notes, report)
    with replication_lock:
        cluster.begin_resync()
        try:
            with replication_context(applying=True, writer=True, allow_primary=True):
                replica_changes = ReplicationJournal.objects.using(REPLICA).filter(
                    status=ReplicationJournal.Statut.PENDING
                )
                touched = set(replica_changes.values_list("model_label", "object_pk"))
                superseded = 0
                for entry in ReplicationJournal.objects.using(PRIMARY).filter(status=ReplicationJournal.Statut.PENDING):
                    if (entry.model_label, entry.object_pk) in touched:
                        ReplicationJournal.objects.using(PRIMARY).filter(seq=entry.seq).update(
                            status=ReplicationJournal.Statut.SUPERSEDED, applied_at=datetime.now(),
                            last_error="Conflit : version de l'instance promue conservée",
                        )
                        superseded += 1
                report["replica_changes"] = replica_changes.count()
                report["conflicts_resolved"] = superseded
            reverse = apply_pending(source=REPLICA, target=PRIMARY, limit=100000, actor=actor)
            if reverse["error"]:
                raise FailoverError(reverse["error"])
            report["reverse_applied"] = reverse["applied"]
            forward = apply_pending(source=PRIMARY, target=REPLICA, limit=100000, actor=actor)
            if forward["error"]:
                raise FailoverError(forward["error"])
            report["recovered_from_primary"] = forward["applied"]
        except Exception:
            cluster._write(resync=False)
            raise
        cluster.finish_resync()
    connections[REPLICA].close()
    check = consistency_check()
    report["consistent"] = check["ok"]
    report["tables_divergent"] = [t["table"] for t in check["tables"] if not t["identical"]]
    test.failback_report = report
    test.failback_at = datetime.now()
    test.notes = notes
    test.status = FailoverTest.Status.COMPLETED
    test.save()
    _event(
        f"Retour à la normale (test #{test.pk}) : {report['reverse_applied']} changement(s) rapatrié(s), "
        f"{report['conflicts_resolved']} conflit(s) résolu(s), cohérence {'OK' if check['ok'] else 'à vérifier'}.",
        actor,
    )
    return test


def cancel(test, actor):
    _require(test, FailoverTest.Status.PREPARED)
    test.status = FailoverTest.Status.CANCELLED
    test.save()
    _event(f"Test de bascule #{test.pk} annulé.", actor)
    return test


def _native_failback(test, actor, notes, report):
    from . import native

    with replication_lock:
        try:
            native.failback(report)
        except Exception as exc:
            cluster._write(resync=False)
            _event(f"Retour à la normale interrompu (test #{test.pk}) : {exc}", actor, OpsEvent.Level.ERROR)
            raise FailoverError(f"Retour à la normale interrompu, service maintenu sur le nœud B : {exc}") from exc
        cluster.finish_resync()
    connections[PRIMARY].close()
    connections[REPLICA].close()
    check = consistency_check()
    report["consistent"] = check["ok"]
    report["tables_divergent"] = [t["table"] for t in check["tables"] if not t["identical"]]
    test.failback_report = report
    test.failback_at = datetime.now()
    test.notes = notes
    test.status = FailoverTest.Status.COMPLETED
    test.save()
    _event(
        f"Retour à la normale (test #{test.pk}) : nœud A rattrapé en {report['catch_up_seconds']} s, "
        f"inversion des rôles en {report['switchover_seconds']} s, {report['errant_transactions']} transaction(s) "
        f"orpheline(s) réintégrée(s), cohérence {'OK' if check['ok'] else 'à vérifier'}.",
        actor,
    )
    return test
