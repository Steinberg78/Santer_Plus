import logging
import threading
from datetime import datetime

from django.conf import settings
from django.db import connections

from .cluster import PRIMARY, cluster

logger = logging.getLogger("santeplus.worker")
_started = threading.Event()
_stop = threading.Event()
_cycle = {"count": 0}


def run_cycle():
    from .backups import run_due_backups
    from .replication import apply_pending, purge_applied

    result = {"replication": None, "backups": []}
    _cycle["count"] += 1
    if cluster.mode == "normal" and not settings.NATIVE_REPLICATION:
        result["replication"] = apply_pending()
        if _cycle["count"] % 720 == 0:
            purge_applied(PRIMARY)
    try:
        result["backups"] = run_due_backups()
    except Exception:
        logger.exception("Planification des sauvegardes en échec")
    if _cycle["count"] % 720 == 1:
        from django.contrib.sessions.models import Session

        Session.objects.filter(expire_date__lt=datetime.now()).delete()
    return result


def loop(interval=None, once=False):
    interval = interval or settings.REPLICATION_INTERVAL_SECONDS
    while not _stop.is_set():
        try:
            run_cycle()
        except Exception:
            logger.exception("Cycle du worker en échec")
        finally:
            connections.close_all()
        if once:
            break
        _stop.wait(interval)


def start_embedded():
    if _started.is_set():
        return
    _started.set()
    thread = threading.Thread(target=loop, name="santeplus-worker", daemon=True)
    thread.start()
    logger.info("Worker de réplication et de sauvegarde démarré (intervalle %ss)", settings.REPLICATION_INTERVAL_SECONDS)
