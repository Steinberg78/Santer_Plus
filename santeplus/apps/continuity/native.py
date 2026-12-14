import re
import subprocess
import time
from datetime import datetime

import MySQLdb
from django.conf import settings

from . import nodes
from .cluster import PRIMARY, REPLICA, cluster
from .tools import mysql_tool

PRIMARY_NODE = settings.NODE_FOR_ALIAS[PRIMARY]
REPLICA_NODE = settings.NODE_FOR_ALIAS[REPLICA]


def active_node():
    return REPLICA_NODE if cluster.active == REPLICA else PRIMARY_NODE


def standby_node():
    return PRIMARY_NODE if active_node() == REPLICA_NODE else REPLICA_NODE


def bootstrap(stdout=None):
    say = stdout or (lambda message: None)
    for name in (PRIMARY_NODE, REPLICA_NODE, "sandbox"):
        fresh = nodes.initialize(name)
        say(f"Nœud {name} : {'initialisé' if fresh else 'déjà initialisé'}")
        nodes.start(name)
        if fresh:
            nodes.bootstrap_accounts(name)
        say(f"Nœud {name} : démarré sur le port {settings.MYSQL_NODES[name]['port']}")
    nodes.make_primary(PRIMARY_NODE)
    nodes.replicate_from(REPLICA_NODE, PRIMARY_NODE)
    nodes.stop("sandbox")
    cluster.reset()
    say("Réplication GTID configurée : nœud A (primaire) → nœud B (réplique en super_read_only)")


def restore_roles(stdout=None):
    say = stdout or (lambda message: None)
    state = cluster.snapshot()
    if state["active"] == REPLICA:
        nodes.start(REPLICA_NODE)
        nodes.make_primary(REPLICA_NODE)
        say("Mode bascule : nœud B actif en primaire, nœud A laissé arrêté jusqu'au retour à la normale.")
        return
    nodes.start(PRIMARY_NODE)
    nodes.make_primary(PRIMARY_NODE)
    nodes.start(REPLICA_NODE)
    status = nodes.replica_status(REPLICA_NODE)
    if status["configured"] and status.get("source_port") == settings.MYSQL_NODES[PRIMARY_NODE]["port"]:
        nodes.make_read_only(REPLICA_NODE)
        nodes.start_replica(REPLICA_NODE)
    else:
        nodes.replicate_from(REPLICA_NODE, PRIMARY_NODE)
    if not state["primary_up"]:
        cluster.reset()
    say("Nœud A primaire, nœud B réplique : rôles rétablis.")


def status():
    active, standby = active_node(), standby_node()
    result = {"active_node": active, "standby_node": standby, "nodes": nodes.overview(), "lag_seconds": None,
              "missing": 0, "error": "", "threads_ok": False}
    by_name = {n["name"]: n for n in result["nodes"]}
    replica = by_name.get(standby)
    primary = by_name.get(active)
    if replica and replica["running"] and replica["status"] and replica["status"]["configured"]:
        st = replica["status"]
        result["threads_ok"] = st["io_running"] == "Yes" and st["sql_running"] == "Yes"
        result["lag_seconds"] = st["seconds_behind"]
        result["error"] = st["io_error"] or st["sql_error"]
        if primary and primary["running"]:
            try:
                missing = nodes.gtid_subtract(standby, primary["gtid"], replica["gtid"])
                result["missing"] = nodes.gtid_count(missing)
            except MySQLdb.Error as exc:
                result["error"] = str(exc)
    return result


def resume_replication():
    nodes.start_replica(standby_node())


def rebuild_replica(actor="admin"):
    from .backups import dump_database

    source, target = active_node(), standby_node()
    nodes.start(target)
    with nodes.session(target) as cur:
        cur.execute("STOP REPLICA")
        cur.execute("RESET REPLICA ALL")
        cur.execute("SET GLOBAL super_read_only = OFF")
        cur.execute(f"DROP DATABASE IF EXISTS `{settings.NATIVE_DB_NAME}`")
        cur.execute("RESET MASTER")
    raw, _, _ = dump_database(source, gtid=True)
    nodes.pipe_sql(target, raw)
    nodes.replicate_from(target, source)


def crash_primary():
    return nodes.kill(PRIMARY_NODE)


def settle_replica(timeout=10):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        st = nodes.replica_status(REPLICA_NODE)
        if not st["configured"] or not st.get("retrieved"):
            return st
        missing = nodes.gtid_subtract(REPLICA_NODE, st["retrieved"], nodes.gtid_executed(REPLICA_NODE))
        if not missing:
            return st
        time.sleep(0.5)
    return nodes.replica_status(REPLICA_NODE)


GTID_EVENT_RE = re.compile(rb"^#(\d{6})\s+(\d{1,2}:\d{2}:\d{2}) server id \d+\s+end_log_pos \d+.*\tGTID\t", re.M)


def oldest_transaction_time(gtid_set):
    if not gtid_set:
        return None
    proc = subprocess.run(
        [mysql_tool("mysqlbinlog"), "--read-from-remote-server", *nodes.client_args(PRIMARY_NODE),
         f"--include-gtids={gtid_set}", *nodes.binary_logs(PRIMARY_NODE)],
        capture_output=True, env=nodes.node_env(), timeout=120,
    )
    match = GTID_EVENT_RE.search(proc.stdout)
    if not match:
        return None
    return datetime.strptime(match.group(1).decode() + " " + match.group(2).decode(), "%y%m%d %H:%M:%S")


def promote_replica():
    nodes.make_primary(REPLICA_NODE)


def replay_errant(errant):
    files = nodes.binary_logs(PRIMARY_NODE)
    proc = subprocess.run(
        [mysql_tool("mysqlbinlog"), "--read-from-remote-server", *nodes.client_args(PRIMARY_NODE),
         f"--include-gtids={errant}", *files],
        capture_output=True, env=nodes.node_env(), timeout=600,
    )
    if proc.returncode != 0:
        raise nodes.NodeError(proc.stderr.decode("utf-8", "replace").strip()[:2000])
    nodes.pipe_sql(REPLICA_NODE, proc.stdout, binary_mode=True)


def failback(report):
    nodes.start(PRIMARY_NODE)
    nodes.make_read_only(PRIMARY_NODE)
    with nodes.session(PRIMARY_NODE) as cur:
        cur.execute("STOP REPLICA")
        cur.execute("RESET REPLICA ALL")
    errant = nodes.gtid_subtract(PRIMARY_NODE, nodes.gtid_executed(PRIMARY_NODE), nodes.gtid_executed(REPLICA_NODE))
    report["errant_transactions"] = nodes.gtid_count(errant)
    report["errant_gtids"] = errant
    if errant:
        replay_errant(errant)
    nodes.replicate_from(PRIMARY_NODE, REPLICA_NODE)
    started = time.monotonic()
    if not nodes.wait_for_gtids(PRIMARY_NODE, nodes.gtid_executed(REPLICA_NODE), timeout=300):
        raise nodes.NodeError("Le nœud A n'a pas rattrapé le nœud B dans le délai imparti.")
    report["catch_up_seconds"] = round(time.monotonic() - started, 2)
    cluster.begin_resync()
    switch_started = time.monotonic()
    nodes.make_read_only(REPLICA_NODE)
    final = nodes.gtid_executed(REPLICA_NODE)
    if not nodes.wait_for_gtids(PRIMARY_NODE, final, timeout=120):
        nodes.make_primary(REPLICA_NODE)
        raise nodes.NodeError("Dernières transactions non rattrapées : bascule inverse annulée, nœud B conservé.")
    nodes.make_primary(PRIMARY_NODE)
    nodes.replicate_from(REPLICA_NODE, PRIMARY_NODE)
    report["switchover_seconds"] = round(time.monotonic() - switch_started, 2)
    report["switched_at"] = datetime.now().isoformat(timespec="seconds")
