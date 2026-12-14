import json
import logging
import threading
from datetime import datetime

from django.conf import settings
from django.db import DatabaseError, router, transaction

from .models import AuditEvent

logger = logging.getLogger("santeplus.audit")
GENESIS_HASH = "0" * 64
_spool_lock = threading.Lock()


def client_ip(request):
    if request is None:
        return None
    forwarded = request.META.get("HTTP_X_FORWARDED_FOR")
    if forwarded and getattr(settings, "TRUST_PROXY", False):
        return forwarded.split(",")[0].strip()
    return request.META.get("REMOTE_ADDR")


def _actor(request, user):
    user = user or (getattr(request, "user", None) if request else None)
    if user is not None and not getattr(user, "is_authenticated", False):
        user = None
    site_code = ""
    if request is not None and getattr(request, "active_site", None):
        site_code = request.active_site.code
    elif user is not None and user.site_id:
        site_code = user.site.code
    return user, site_code


def log_event(
    request, action, *, object_type="", object_id="", patient=None, resultat=AuditEvent.Resultat.SUCCES,
    motif="", details="", user=None, username=None,
):
    actor, site_code = _actor(request, user)
    record = {
        "horodatage": datetime.now().isoformat(),
        "user_id": actor.pk if actor else None,
        "username": username or (actor.username if actor else "anonyme"),
        "role": actor.role if actor else "",
        "site_code": site_code,
        "action": action,
        "object_type": object_type,
        "object_id": str(object_id or "")[:40],
        "patient_identifiant": getattr(patient, "identifiant", patient or "") or "",
        "resultat": resultat,
        "motif": (motif or "")[:200],
        "details": details or "",
        "ip": client_ip(request),
        "user_agent": (request.META.get("HTTP_USER_AGENT", "")[:255] if request else ""),
    }
    from apps.continuity.cluster import cluster

    if not cluster.is_writable():
        _spool(record)
        return None
    try:
        return write_record(record)
    except DatabaseError:
        logger.exception("Écriture d'audit impossible, mise en file locale")
        _spool(record)
        return None


def write_record(record, using=None):
    using = using or router.db_for_write(AuditEvent)
    with transaction.atomic(using=using):
        last = AuditEvent.objects.using(using).select_for_update().order_by("-id").only("hash").first()
        event = AuditEvent(
            horodatage=datetime.fromisoformat(record["horodatage"]),
            user_id=record["user_id"],
            username=record["username"],
            role=record["role"],
            site_code=record["site_code"],
            action=record["action"],
            object_type=record["object_type"],
            object_id=record["object_id"],
            patient_identifiant=record["patient_identifiant"],
            resultat=record["resultat"],
            motif=record["motif"],
            details=record["details"],
            ip=record["ip"],
            user_agent=record["user_agent"],
            prev_hash=last.hash if last else GENESIS_HASH,
        )
        event.hash = event.compute_hash()
        event.save(using=using, force_insert=True)
    return event


def _spool(record):
    settings.AUDIT_SPOOL_FILE.parent.mkdir(parents=True, exist_ok=True)
    with _spool_lock, open(settings.AUDIT_SPOOL_FILE, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(record, ensure_ascii=False) + "\n")


def spool_size():
    path = settings.AUDIT_SPOOL_FILE
    if not path.exists():
        return 0
    with open(path, encoding="utf-8") as fh:
        return sum(1 for line in fh if line.strip())


def flush_spool(using=None):
    path = settings.AUDIT_SPOOL_FILE
    if not path.exists():
        return 0
    with _spool_lock:
        lines = [line for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
        written = 0
        for line in lines:
            write_record(json.loads(line), using=using)
            written += 1
        path.unlink()
    return written


def verify_chain(using=None):
    qs = AuditEvent.objects.using(using) if using else AuditEvent.objects.all()
    known_hashes = {GENESIS_HASH}
    altered, orphans, total, forks = [], [], 0, 0
    children = {}
    for event in qs.order_by("id").iterator(chunk_size=2000):
        total += 1
        if event.compute_hash() != event.hash:
            altered.append(event.pk)
        known_hashes.add(event.hash)
        children[event.prev_hash] = children.get(event.prev_hash, 0) + 1
    for event in qs.only("id", "prev_hash").order_by("id").iterator(chunk_size=2000):
        if event.prev_hash not in known_hashes:
            orphans.append(event.pk)
    forks = sum(1 for count in children.values() if count > 1)
    return {
        "total": total,
        "altered": altered,
        "orphans": orphans,
        "forks": forks,
        "ok": not altered and not orphans,
    }
