import json
import os
import threading
from contextlib import contextmanager
from datetime import datetime

from django.conf import settings

PRIMARY = "default"
REPLICA = "replica"
OPS = "ops"


class ClusterState:
    DEFAULTS = {
        "primary_up": True,
        "active": PRIMARY,
        "resync": False,
        "outage_started_at": None,
        "promoted_at": None,
        "failover_test_id": None,
        "changed_at": None,
    }

    def __init__(self, path=None):
        self._path = path
        self._lock = threading.RLock()
        self._cache = None
        self._mtime = None

    @property
    def path(self):
        return self._path or settings.CLUSTER_STATE_FILE

    def _read(self):
        path = self.path
        try:
            mtime = os.path.getmtime(path)
        except OSError:
            return dict(self.DEFAULTS)
        if self._cache is not None and mtime == self._mtime:
            return dict(self._cache)
        try:
            with open(path, encoding="utf-8") as fh:
                data = {**self.DEFAULTS, **json.load(fh)}
        except (OSError, ValueError):
            data = dict(self.DEFAULTS)
        self._cache, self._mtime = data, mtime
        return dict(data)

    def _write(self, **changes):
        with self._lock:
            data = self._read()
            data.update(changes)
            data["changed_at"] = datetime.now().isoformat(timespec="seconds")
            path = self.path
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(".tmp")
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(data, fh, indent=2)
            os.replace(tmp, path)
            self._cache, self._mtime = None, None
            return data

    def snapshot(self):
        data = self._read()
        data["mode"] = self.mode_of(data)
        return data

    @staticmethod
    def mode_of(data):
        if data["resync"]:
            return "resync"
        if data["active"] == REPLICA:
            return "failover"
        if not data["primary_up"]:
            return "degraded"
        return "normal"

    @property
    def mode(self):
        return self.mode_of(self._read())

    @property
    def primary_up(self):
        return self._read()["primary_up"]

    @property
    def active(self):
        return self._read()["active"]

    def read_alias(self):
        data = self._read()
        if data["active"] == REPLICA or not data["primary_up"]:
            return REPLICA
        return PRIMARY

    write_alias = read_alias

    def is_writable(self):
        return self.mode in ("normal", "failover")

    def replica_writable(self):
        data = self._read()
        return data["active"] == REPLICA and not data["resync"]

    def mark_primary_down(self, test_id=None):
        return self._write(primary_up=False, outage_started_at=datetime.now().isoformat(), failover_test_id=test_id)

    def promote_replica(self):
        return self._write(active=REPLICA, promoted_at=datetime.now().isoformat())

    def begin_resync(self):
        return self._write(resync=True, primary_up=True)

    def finish_resync(self):
        return self._write(
            resync=False, active=PRIMARY, primary_up=True, outage_started_at=None, promoted_at=None,
            failover_test_id=None,
        )

    def reset(self):
        return self._write(**{k: v for k, v in self.DEFAULTS.items() if k != "changed_at"})


cluster = ClusterState()

_local = threading.local()


def is_applying():
    return getattr(_local, "applying", False)


def is_replica_writer():
    return getattr(_local, "writer", False)


def primary_access_allowed():
    return getattr(_local, "allow_primary", False)


@contextmanager
def replication_context(applying=True, writer=True, allow_primary=False):
    from django.db import connections

    previous = (is_applying(), is_replica_writer(), primary_access_allowed())
    _local.applying, _local.writer, _local.allow_primary = applying, writer, allow_primary or previous[2]
    replica = connections[REPLICA]
    if writer and replica.connection is not None:
        with replica.cursor() as cursor:
            cursor.execute("SET SESSION TRANSACTION READ WRITE")
    try:
        yield
    finally:
        _local.applying, _local.writer, _local.allow_primary = previous
        if writer and replica.connection is not None and not cluster.replica_writable() and not previous[1]:
            with replica.cursor() as cursor:
                cursor.execute("SET SESSION TRANSACTION READ ONLY")


@contextmanager
def primary_access():
    previous = primary_access_allowed()
    _local.allow_primary = True
    try:
        yield
    finally:
        _local.allow_primary = previous
