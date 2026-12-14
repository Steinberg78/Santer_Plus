import base64
import gzip
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import time
import zipfile
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

from cryptography.fernet import Fernet, InvalidToken
from django.conf import settings
from django.db import connections

from .cluster import OPS, PRIMARY, REPLICA, cluster, primary_access, replication_context
from .models import BackupRecord, BackupSchedule, OpsEvent, ReplicationJournal
from .replication import ExactEncoder, apply_entry, table_names
from .tools import BackupError, mysql_tool

INSERT_RE = re.compile(rb"^INSERT INTO `([^`]+)`")
GTID_PURGED_RE = re.compile(rb"GTID_PURGED=/\*!80000 '\+'\*/ '([^']*)'", re.S)
PITR_LOGICAL_DB = "santeplus_pitr"
SANDBOX = "sandbox"


def _fernet():
    key = settings.BACKUP_ENCRYPTION_KEY
    if not key:
        key = base64.urlsafe_b64encode(hashlib.sha256((settings.SECRET_KEY + ":backup").encode()).digest())
    return Fernet(key)


def _alias_args(alias):
    db = settings.DATABASES[alias]
    return ["--host", db["HOST"] or "127.0.0.1", "--port", str(db["PORT"] or 3306), "--user", db["USER"]]


def _alias_env(alias):
    env = os.environ.copy()
    env["MYSQL_PWD"] = settings.DATABASES[alias]["PASSWORD"]
    return env


def _write_encrypted(raw_bytes, filename):
    settings.BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    blob = _fernet().encrypt(gzip.compress(raw_bytes, compresslevel=6))
    path = settings.BACKUP_DIR / filename
    path.write_bytes(blob)
    return path, len(blob), hashlib.sha256(blob).hexdigest()


def read_decrypted(record):
    path = Path(record.file_path)
    if not path.is_file():
        raise BackupError("Fichier de sauvegarde introuvable.")
    blob = path.read_bytes()
    if hashlib.sha256(blob).hexdigest() != record.sha256:
        raise BackupError("Empreinte SHA-256 différente : fichier altéré ou incomplet.")
    try:
        return gzip.decompress(_fernet().decrypt(blob))
    except InvalidToken as exc:
        raise BackupError("Déchiffrement impossible : clé invalide ou fichier corrompu.") from exc


def _finish(record, status, message="", started=None):
    record.status = status
    record.finished_at = datetime.now()
    if started is not None:
        record.duration_seconds = round(time.monotonic() - started, 3)
    record.message = message
    record.save()
    level = OpsEvent.Level.INFO if status == BackupRecord.Status.SUCCESS else OpsEvent.Level.ERROR
    OpsEvent.objects.using(OPS).create(
        level=level, category="sauvegarde",
        message=f"{record.get_kind_display()} #{record.pk} : {record.get_status_display()}. {message}".strip(),
        actor=record.triggered_by,
    )
    return record


def current_node():
    return settings.NODE_FOR_ALIAS[cluster.read_alias()]


def dump_database(source, gtid=False):
    if settings.NATIVE_REPLICATION:
        from . import nodes

        args, env = nodes.client_args(source), nodes.node_env()
        target = ["--set-gtid-purged=ON" if gtid else "--set-gtid-purged=OFF", "--databases", settings.NATIVE_DB_NAME]
    else:
        args, env = _alias_args(source), _alias_env(source)
        target = ["--set-gtid-purged=OFF", settings.DATABASES[source]["NAME"]]
    command = [
        mysql_tool("mysqldump"), *args, "--single-transaction", "--skip-extended-insert", "--routines", "--triggers",
        "--no-tablespaces", "--hex-blob", "--default-character-set=utf8mb4", *target,
    ]
    proc = subprocess.run(command, capture_output=True, env=env, timeout=3600)
    if proc.returncode != 0:
        raise BackupError(proc.stderr.decode("utf-8", "replace").strip()[:2000])
    counts = {}
    for line in proc.stdout.splitlines():
        match = INSERT_RE.match(line)
        if match:
            table = match.group(1).decode()
            counts[table] = counts.get(table, 0) + 1
    gtid_match = GTID_PURGED_RE.search(proc.stdout)
    gtid_set = gtid_match.group(1).decode().replace("\n", "") if gtid_match else ""
    return proc.stdout, counts, gtid_set


def run_full_backup(actor="planificateur", scheduled=False):
    native = settings.NATIVE_REPLICATION
    source = current_node() if native else cluster.read_alias()
    database = settings.NATIVE_DB_NAME if native else settings.DATABASES[source]["NAME"]
    record = BackupRecord.objects.create(
        kind=BackupRecord.Kind.FULL, started_at=datetime.now(), database=database, node=source if native else "",
        triggered_by=actor, scheduled=scheduled,
    )
    started = time.monotonic()
    try:
        raw, counts, gtid_set = dump_database(source, gtid=native)
        filename = f"santeplus_full_{datetime.now():%Y%m%d_%H%M%S}_{record.pk}.sql.gz.enc"
        path, size, digest = _write_encrypted(raw, filename)
        record.file_path, record.size_bytes, record.sha256, record.row_counts = str(path), size, digest, counts
        record.gtid_set = gtid_set
        detail = f"{sum(counts.values())} lignes, {len(counts)} tables"
        if native:
            detail += f", point de cohérence GTID enregistré (nœud {source.upper()})"
        _finish(record, BackupRecord.Status.SUCCESS, detail + ".", started)
    except Exception as exc:
        _finish(record, BackupRecord.Status.FAILED, str(exc), started)
    schedule = BackupSchedule.load()
    schedule.last_full_run = record.started_at
    schedule.save(update_fields=["last_full_run"])
    return record


def run_incremental_backup(actor="planificateur", scheduled=False):
    if settings.NATIVE_REPLICATION:
        record = _incremental_binlogs(actor, scheduled)
    else:
        record = _incremental_journal(actor, scheduled)
    schedule = BackupSchedule.load()
    schedule.last_incremental_run = record.started_at
    schedule.save(update_fields=["last_incremental_run"])
    return record


def _archived_binlogs():
    archived = set()
    for files in BackupRecord.objects.filter(
        kind=BackupRecord.Kind.INCREMENTAL, status__in=[BackupRecord.Status.SUCCESS, BackupRecord.Status.PURGED]
    ).values_list("binlog_files", flat=True):
        archived.update(files or [])
    return archived


def _incremental_binlogs(actor, scheduled):
    from . import nodes

    source = settings.NODE_FOR_ALIAS[cluster.write_alias()]
    record = BackupRecord.objects.create(
        kind=BackupRecord.Kind.INCREMENTAL, started_at=datetime.now(), database=settings.NATIVE_DB_NAME, node=source,
        triggered_by=actor, scheduled=scheduled,
    )
    started = time.monotonic()
    workdir = settings.BACKUP_DIR / f"tmp_incr_{record.pk}"
    try:
        nodes.flush_binary_logs(source)
        closed = nodes.binary_logs(source)[:-1]
        archived = _archived_binlogs()
        new = [f for f in closed if f"{source}:{f}" not in archived]
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w", zipfile.ZIP_STORED) as bundle:
            for path in nodes.fetch_binlogs(source, new, workdir):
                bundle.write(path, arcname=f"{source}/{path.name}")
        filename = f"santeplus_binlog_{datetime.now():%Y%m%d_%H%M%S}_{record.pk}.zip.gz.enc"
        path, size, digest = _write_encrypted(buffer.getvalue(), filename)
        record.file_path, record.size_bytes, record.sha256 = str(path), size, digest
        record.binlog_files = [f"{source}:{f}" for f in new]
        record.row_counts = {"binlog_files": len(new)}
        record.gtid_set = nodes.gtid_executed(source)
        _finish(record, BackupRecord.Status.SUCCESS,
                f"{len(new)} journal(aux) binaire(s) archivé(s) depuis le nœud {source.upper()}.", started)
    except Exception as exc:
        _finish(record, BackupRecord.Status.FAILED, str(exc), started)
    finally:
        shutil.rmtree(workdir, ignore_errors=True)
    return record


def _incremental_journal(actor, scheduled):
    alias = cluster.read_alias()
    database = settings.DATABASES[alias]["NAME"]
    previous = (
        BackupRecord.objects.filter(kind=BackupRecord.Kind.INCREMENTAL, status=BackupRecord.Status.SUCCESS, database=database)
        .order_by("-seq_to").first()
    )
    seq_from = (previous.seq_to + 1) if previous and previous.seq_to is not None else 0
    record = BackupRecord.objects.create(
        kind=BackupRecord.Kind.INCREMENTAL, started_at=datetime.now(), database=database,
        triggered_by=actor, scheduled=scheduled, seq_from=seq_from,
    )
    started = time.monotonic()
    try:
        with primary_access():
            entries = list(
                ReplicationJournal.objects.using(alias).filter(seq__gte=seq_from).order_by("seq").values(
                    "seq", "model_label", "object_pk", "operation", "payload", "origin", "created_at"
                )
            )
        raw = json.dumps({"database": database, "entries": entries}, cls=ExactEncoder, ensure_ascii=False).encode()
        record.seq_to = entries[-1]["seq"] if entries else max(seq_from - 1, 0)
        filename = f"santeplus_incr_{datetime.now():%Y%m%d_%H%M%S}_{record.pk}.json.gz.enc"
        path, size, digest = _write_encrypted(raw, filename)
        record.file_path, record.size_bytes, record.sha256 = str(path), size, digest
        record.row_counts = {"replication_journal": len(entries)}
        _finish(record, BackupRecord.Status.SUCCESS, f"{len(entries)} changement(s) du journal exporté(s).", started)
    except Exception as exc:
        _finish(record, BackupRecord.Status.FAILED, str(exc), started)
    return record


def verify_backup(record):
    raw = read_decrypted(record)
    if record.kind == BackupRecord.Kind.INCREMENTAL:
        if record.binlog_files or raw[:2] == b"PK":
            with zipfile.ZipFile(io.BytesIO(raw)) as bundle:
                if bundle.testzip() is not None:
                    raise BackupError("Archive de journaux binaires corrompue.")
        else:
            json.loads(raw)
    elif b"CREATE TABLE" not in raw:
        raise BackupError("Contenu SQL inattendu.")
    return len(raw)


def prepare_sandbox():
    from . import nodes

    nodes.start(SANDBOX)
    with nodes.session(SANDBOX) as cur:
        cur.execute("STOP REPLICA")
        cur.execute("RESET REPLICA ALL")
        cur.execute("SET GLOBAL super_read_only = OFF")
        cur.execute("SET GLOBAL read_only = OFF")
        cur.execute(f"DROP DATABASE IF EXISTS `{settings.NATIVE_DB_NAME}`")
        cur.execute("RESET MASTER")


def sandbox_counts(tables):
    from . import nodes

    counts = {}
    with nodes.session(SANDBOX) as cur:
        for table in tables:
            cur.execute(f"SELECT COUNT(*) FROM `{settings.NATIVE_DB_NAME}`.`{table}`")
            counts[table] = cur.fetchone()[0]
    return counts


def restore_test(source, actor):
    if source.kind != BackupRecord.Kind.FULL or source.status != BackupRecord.Status.SUCCESS:
        raise BackupError("Seule une sauvegarde complète réussie peut être restaurée.")
    native = settings.NATIVE_REPLICATION
    target = f"{SANDBOX}:{settings.NATIVE_DB_NAME}" if native else settings.DB_RESTORE_TEST_NAME
    record = BackupRecord.objects.create(
        kind=BackupRecord.Kind.RESTORE_TEST, started_at=datetime.now(), database=target, source=source,
        triggered_by=actor, encrypted=False, node=SANDBOX if native else "",
    )
    started = time.monotonic()
    try:
        raw = read_decrypted(source)
        if native:
            from . import nodes

            prepare_sandbox()
            nodes.pipe_sql(SANDBOX, raw)
            restored = sandbox_counts(source.row_counts)
            record.gtid_set = nodes.gtid_executed(SANDBOX)
            nodes.stop(SANDBOX)
            where = "instance isolée (bac à sable) arrêtée après contrôle"
        else:
            restore_into(raw, target)
            restored = {}
            with connections[OPS].cursor() as cursor:
                for table in source.row_counts:
                    cursor.execute(f"SELECT COUNT(*) FROM `{target}`.`{table}`")
                    restored[table] = cursor.fetchone()[0]
                cursor.execute(f"DROP DATABASE IF EXISTS `{target}`")
            where = "base de test supprimée"
        record.row_counts = restored
        mismatches = [t for t, n in source.row_counts.items() if restored.get(t) != n]
        if native and source.gtid_set and record.gtid_set != source.gtid_set:
            mismatches.append("ensemble GTID")
        if mismatches:
            _finish(record, BackupRecord.Status.FAILED, "Écarts de volumétrie : " + ", ".join(mismatches), started)
        else:
            _finish(record, BackupRecord.Status.SUCCESS,
                    f"Restauration isolée vérifiée : {sum(restored.values())} lignes conformes, {where}.", started)
    except Exception as exc:
        _finish(record, BackupRecord.Status.FAILED, str(exc), started)
    return record


def restore_into(raw_sql, database, alias=OPS):
    if not re.fullmatch(r"[A-Za-z0-9_]+", database):
        raise BackupError("Nom de base invalide.")
    with connections[alias].cursor() as cursor:
        cursor.execute(f"DROP DATABASE IF EXISTS `{database}`")
        cursor.execute(f"CREATE DATABASE `{database}` CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci")
    proc = subprocess.run(
        [mysql_tool("mysql"), *_alias_args(alias), "--default-character-set=utf8mb4", database],
        input=raw_sql, capture_output=True, env=_alias_env(alias), timeout=3600,
    )
    if proc.returncode != 0:
        raise BackupError(proc.stderr.decode("utf-8", "replace").strip()[:2000])


def point_in_time_restore(target_time, actor):
    if target_time > datetime.now():
        raise BackupError("La date cible ne peut pas être dans le futur.")
    full = (
        BackupRecord.objects.filter(kind=BackupRecord.Kind.FULL, status=BackupRecord.Status.SUCCESS,
                                    started_at__lte=target_time)
        .order_by("-started_at").first()
    )
    if full is None:
        raise BackupError("Aucune sauvegarde complète antérieure à la date demandée.")
    native = settings.NATIVE_REPLICATION
    record = BackupRecord.objects.create(
        kind=BackupRecord.Kind.PITR, started_at=datetime.now(), target_time=target_time, source=full,
        database=f"{SANDBOX}:{settings.NATIVE_DB_NAME}" if native else PITR_LOGICAL_DB,
        node=SANDBOX if native else "", triggered_by=actor, encrypted=False,
    )
    started = time.monotonic()
    try:
        if native:
            replayed = _pitr_native(full, target_time, record)
            counts = sandbox_counts(table_names())
            where = (f"bac à sable {settings.NODE_HOST}:{settings.MYSQL_NODES[SANDBOX]['port']}, "
                     f"base {settings.NATIVE_DB_NAME}")
            detail = f"{replayed} journal(aux) binaire(s) rejoué(s)"
        else:
            replayed = _pitr_logical(full, target_time)
            counts = {}
            with connections[OPS].cursor() as cursor:
                for table in table_names():
                    cursor.execute(f"SELECT COUNT(*) FROM `{PITR_LOGICAL_DB}`.`{table}`")
                    counts[table] = cursor.fetchone()[0]
            where = f"base {PITR_LOGICAL_DB}"
            detail = f"{replayed} changement(s) du journal rejoué(s)"
        record.row_counts = counts
        _finish(record, BackupRecord.Status.SUCCESS,
                f"État au {target_time:%d/%m/%Y %H:%M:%S} reconstitué depuis la sauvegarde #{full.pk} : {detail}, "
                f"{sum(counts.values())} lignes — {where}.", started)
    except Exception as exc:
        _finish(record, BackupRecord.Status.FAILED, str(exc), started)
    return record


def _pitr_native(full, target_time, record):
    from . import nodes

    workdir = settings.BACKUP_DIR / f"tmp_pitr_{record.pk}"
    try:
        prepare_sandbox()
        nodes.pipe_sql(SANDBOX, read_decrypted(full))
        streams = {}
        archives = BackupRecord.objects.filter(
            kind=BackupRecord.Kind.INCREMENTAL, status=BackupRecord.Status.SUCCESS,
            started_at__gte=full.started_at - timedelta(minutes=1),
        ).exclude(binlog_files=[]).order_by("started_at")
        for archive in archives:
            with zipfile.ZipFile(io.BytesIO(read_decrypted(archive))) as bundle:
                bundle.extractall(workdir)
        for name in settings.NODE_FOR_ALIAS.values():
            if nodes.is_initialized(name) and nodes.is_running(name):
                nodes.fetch_binlogs(name, nodes.binary_logs(name), workdir / name)
        for folder in sorted(p for p in workdir.iterdir() if p.is_dir()) if workdir.exists() else []:
            streams[folder.name] = sorted(folder.iterdir(), key=lambda p: p.name)
        replayed = 0
        stop = target_time.strftime("%Y-%m-%d %H:%M:%S")
        for name in sorted(streams):
            files = streams[name]
            proc = subprocess.run(
                [mysql_tool("mysqlbinlog"), f"--stop-datetime={stop}", *[str(f) for f in files]],
                capture_output=True, timeout=1800,
            )
            if proc.returncode != 0:
                raise BackupError(proc.stderr.decode("utf-8", "replace").strip()[:2000])
            nodes.pipe_sql(SANDBOX, proc.stdout, binary_mode=True)
            replayed += len(files)
        record.gtid_set = nodes.gtid_executed(SANDBOX)
        record.binlog_files = [f"{name}:{f.name}" for name, files in streams.items() for f in files]
        return replayed
    finally:
        shutil.rmtree(workdir, ignore_errors=True)


def _pitr_logical(full, target_time):
    restore_into(read_decrypted(full), PITR_LOGICAL_DB)
    with connections[OPS].cursor() as cursor:
        cursor.execute(f"SELECT COALESCE(MAX(seq), 0) FROM `{PITR_LOGICAL_DB}`.replication_journal")
        baseline = cursor.fetchone()[0]
    entries = {}
    for archive in BackupRecord.objects.filter(kind=BackupRecord.Kind.INCREMENTAL, status=BackupRecord.Status.SUCCESS):
        for item in json.loads(read_decrypted(archive))["entries"]:
            item["created_at"] = datetime.fromisoformat(item["created_at"])
            entries[(item["origin"], item["seq"])] = item
    with primary_access():
        for alias in (PRIMARY, REPLICA):
            try:
                rows = ReplicationJournal.objects.using(alias).values(
                    "seq", "model_label", "object_pk", "operation", "payload", "origin", "created_at")
                for item in rows:
                    entries[(item["origin"], item["seq"])] = item
            except Exception:
                continue
    selected = sorted(
        (e for e in entries.values() if e["created_at"] <= target_time and (e["origin"] != PRIMARY or e["seq"] > baseline)),
        key=lambda e: (e["created_at"], e["seq"]),
    )
    alias = "pitr"
    connections.settings[alias] = {**connections.settings[OPS], "NAME": PITR_LOGICAL_DB}
    try:
        with replication_context(applying=True, writer=False):
            for item in selected:
                apply_entry(SimpleNamespace(**item), alias)
    finally:
        connections[alias].close()
        del connections[alias]
        del connections.settings[alias]
    return len(selected)


def apply_retention():
    schedule = BackupSchedule.load()
    limit = datetime.now() - timedelta(days=schedule.retention_days)
    purged = 0
    for record in BackupRecord.objects.filter(
        kind__in=[BackupRecord.Kind.FULL, BackupRecord.Kind.INCREMENTAL],
        status=BackupRecord.Status.SUCCESS, started_at__lt=limit,
    ):
        path = Path(record.file_path)
        if path.is_file():
            path.unlink()
        record.status = BackupRecord.Status.PURGED
        record.save(update_fields=["status"])
        purged += 1
    return purged


def run_due_backups():
    schedule = BackupSchedule.load()
    if not schedule.enabled:
        return []
    now = datetime.now()
    done = []
    full_due_today = datetime.combine(now.date(), schedule.full_time)
    if now >= full_due_today and (schedule.last_full_run is None or schedule.last_full_run < full_due_today):
        done.append(run_full_backup(scheduled=True))
    interval = timedelta(minutes=max(schedule.incremental_interval_minutes, 1))
    if schedule.last_incremental_run is None or now - schedule.last_incremental_run >= interval:
        done.append(run_incremental_backup(scheduled=True))
    if done:
        apply_retention()
    return done
