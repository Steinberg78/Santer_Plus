import os
import re
import subprocess
import sys
import time
from contextlib import contextmanager
from pathlib import Path

import MySQLdb
import MySQLdb.cursors
from django.conf import settings

from .tools import mysql_tool

DETACHED = 0x00000008 | 0x00000200 | 0x08000000 if sys.platform == "win32" else 0


class NodeError(Exception):
    pass


def node(name):
    try:
        return settings.MYSQL_NODES[name]
    except KeyError as exc:
        raise NodeError(f"Nœud inconnu : {name}") from exc


def node_dir(name):
    return settings.MYSQL_DATA_ROOT / name


def datadir(name):
    return node_dir(name) / "data"


def ini_path(name):
    return node_dir(name) / "my.ini"


def pid_path(name):
    return node_dir(name) / "mysqld.pid"


def error_log(name):
    return node_dir(name) / "mysqld.err"


def _posix(path):
    return str(path).replace("\\", "/")


def write_config(name):
    cfg = node(name)
    mysqld = Path(mysql_tool("mysqld"))
    lines = [
        "[mysqld]",
        f"basedir={_posix(mysqld.parent.parent)}",
        f"datadir={_posix(datadir(name))}",
        f"port={cfg['port']}",
        "bind_address=127.0.0.1",
        "mysqlx=OFF",
        f"server_id={cfg['server_id']}",
        f"log_bin=sp-{name}-bin",
        f"relay_log=sp-{name}-relay",
        "binlog_format=ROW",
        "binlog_row_image=FULL",
        "binlog_expire_logs_seconds=1209600",
        "gtid_mode=ON",
        "enforce_gtid_consistency=ON",
        "log_replica_updates=ON",
        "relay_log_recovery=ON",
        "skip_replica_start=ON",
        "read_only=ON",
        "super_read_only=ON",
        "auto_increment_increment=2",
        f"auto_increment_offset={cfg['offset']}",
        "character_set_server=utf8mb4",
        "collation_server=utf8mb4_unicode_ci",
        "default_time_zone='+01:00'",
        "innodb_buffer_pool_size=128M",
        "innodb_flush_log_at_trx_commit=1",
        "sync_binlog=1",
        "max_connections=200",
        f"log_error={_posix(error_log(name))}",
        f"pid_file={_posix(pid_path(name))}",
        "",
    ]
    node_dir(name).mkdir(parents=True, exist_ok=True)
    ini_path(name).write_text("\n".join(lines), encoding="utf-8")


def is_initialized(name):
    return (datadir(name) / "mysql").is_dir()


def initialize(name):
    if is_initialized(name):
        return False
    write_config(name)
    proc = subprocess.run(
        [mysql_tool("mysqld"), f"--defaults-file={ini_path(name)}", "--initialize-insecure"],
        capture_output=True, timeout=600,
    )
    if proc.returncode != 0 or not is_initialized(name):
        raise NodeError(f"Initialisation du nœud {name} impossible : {_tail(error_log(name))}")
    return True


def _tail(path, lines=6):
    try:
        return " | ".join(Path(path).read_text(encoding="utf-8", errors="replace").splitlines()[-lines:])
    except OSError:
        return "journal indisponible"


def connect(name, password=None, db=None, timeout=2):
    cfg = node(name)
    return MySQLdb.connect(
        host=settings.NODE_HOST, port=cfg["port"], user=settings.NODE_USER,
        passwd=settings.NODE_PASSWORD if password is None else password,
        db=db or "", charset="utf8mb4", connect_timeout=timeout, autocommit=True,
    )


@contextmanager
def session(name, dict_cursor=False):
    conn = connect(name)
    try:
        yield conn.cursor(MySQLdb.cursors.DictCursor) if dict_cursor else conn.cursor()
    finally:
        conn.close()


def is_running(name):
    try:
        connect(name, timeout=1).close()
        return True
    except MySQLdb.OperationalError as exc:
        return exc.args[0] in (1045, 1130)


def start(name, timeout=90):
    if is_running(name):
        return False
    if not is_initialized(name):
        raise NodeError(f"Le nœud {name} n'est pas initialisé.")
    write_config(name)
    kwargs = {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL, "close_fds": True}
    if sys.platform == "win32":
        kwargs["creationflags"] = DETACHED
    else:
        kwargs["start_new_session"] = True
    subprocess.Popen([mysql_tool("mysqld"), f"--defaults-file={ini_path(name)}"], **kwargs)
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if is_running(name):
            return True
        time.sleep(0.5)
    raise NodeError(f"Le nœud {name} n'a pas démarré : {_tail(error_log(name))}")


def stop(name, timeout=60):
    if not is_running(name):
        return False
    cfg = node(name)
    env = os.environ.copy()
    env["MYSQL_PWD"] = settings.NODE_PASSWORD
    subprocess.run(
        [mysql_tool("mysqladmin"), "--host", settings.NODE_HOST, "--port", str(cfg["port"]),
         "--user", settings.NODE_USER, "shutdown"],
        capture_output=True, env=env, timeout=timeout,
    )
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if not is_running(name):
            return True
        time.sleep(0.5)
    raise NodeError(f"Arrêt du nœud {name} non confirmé.")


def kill(name):
    try:
        pid = int(pid_path(name).read_text().strip())
    except (OSError, ValueError) as exc:
        raise NodeError(f"PID du nœud {name} introuvable.") from exc
    if sys.platform == "win32":
        subprocess.run(["taskkill", "/PID", str(pid), "/F"], capture_output=True)
    else:
        os.kill(pid, 9)
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        if not is_running(name):
            return pid
        time.sleep(0.3)
    raise NodeError(f"Le processus {pid} du nœud {name} ne s'est pas arrêté.")


def bootstrap_accounts(name):
    conn = connect(name, password="")
    cur = conn.cursor()
    try:
        cur.execute("SET SESSION sql_log_bin = 0")
        cur.execute("SET GLOBAL super_read_only = OFF")
        password = settings.NODE_PASSWORD
        repl_user, repl_password = settings.REPLICATION_USER, settings.REPLICATION_PASSWORD
        cur.execute("ALTER USER 'root'@'localhost' IDENTIFIED BY %s", [password])
        for host in ("127.0.0.1", "::1"):
            cur.execute(f"CREATE USER IF NOT EXISTS 'root'@'{host}' IDENTIFIED BY %s", [password])
            cur.execute(f"GRANT ALL PRIVILEGES ON *.* TO 'root'@'{host}' WITH GRANT OPTION")
        for host in ("127.0.0.1", "localhost"):
            cur.execute(f"CREATE USER IF NOT EXISTS '{repl_user}'@'{host}' IDENTIFIED BY %s", [repl_password])
            cur.execute(f"GRANT REPLICATION SLAVE, REPLICATION CLIENT ON *.* TO '{repl_user}'@'{host}'")
        cur.execute("SET GLOBAL super_read_only = ON")
    finally:
        conn.close()


def make_primary(name):
    with session(name) as cur:
        cur.execute("STOP REPLICA")
        cur.execute("RESET REPLICA ALL")
        cur.execute("SET GLOBAL super_read_only = OFF")
        cur.execute("SET GLOBAL read_only = OFF")


def make_read_only(name):
    with session(name) as cur:
        cur.execute("SET GLOBAL super_read_only = ON")


def replicate_from(replica, source):
    with session(replica) as cur:
        cur.execute("SET GLOBAL super_read_only = ON")
        cur.execute("STOP REPLICA")
        cur.execute("RESET REPLICA ALL")
        cur.execute(
            "CHANGE REPLICATION SOURCE TO SOURCE_HOST=%s, SOURCE_PORT=%s, SOURCE_USER=%s, SOURCE_PASSWORD=%s, "
            "SOURCE_AUTO_POSITION=1, SOURCE_SSL=1, GET_SOURCE_PUBLIC_KEY=1, SOURCE_CONNECT_RETRY=5, "
            "SOURCE_RETRY_COUNT=86400",
            [settings.NODE_HOST, node(source)["port"], settings.REPLICATION_USER, settings.REPLICATION_PASSWORD],
        )
        cur.execute("START REPLICA")


def start_replica(name):
    with session(name) as cur:
        cur.execute("START REPLICA")


def gtid_executed(name):
    with session(name) as cur:
        cur.execute("SELECT @@GLOBAL.gtid_executed")
        return (cur.fetchone()[0] or "").replace("\n", "")


def gtid_subtract(name, a, b):
    with session(name) as cur:
        cur.execute("SELECT GTID_SUBTRACT(%s, %s)", [a or "", b or ""])
        return (cur.fetchone()[0] or "").replace("\n", "")


def gtid_count(gtid_set):
    total = 0
    for part in (gtid_set or "").replace("\n", "").split(","):
        part = part.strip()
        if not part:
            continue
        for interval in part.split(":")[1:]:
            if re.fullmatch(r"\d+-\d+", interval):
                lo, hi = map(int, interval.split("-"))
                total += hi - lo + 1
            elif interval.isdigit():
                total += 1
    return total


def wait_for_gtids(name, gtid_set, timeout=60):
    with session(name) as cur:
        cur.execute("SELECT WAIT_FOR_EXECUTED_GTID_SET(%s, %s)", [gtid_set, timeout])
        return cur.fetchone()[0] == 0


def replica_status(name):
    with session(name, dict_cursor=True) as cur:
        cur.execute("SHOW REPLICA STATUS")
        row = cur.fetchone()
        cur.execute("SELECT @@GLOBAL.super_read_only AS sro, @@GLOBAL.read_only AS ro, @@GLOBAL.server_uuid AS uuid")
        flags = cur.fetchone()
        cur.execute(
            "SELECT MAX(LAST_APPLIED_TRANSACTION_ORIGINAL_COMMIT_TIMESTAMP) AS last_commit "
            "FROM performance_schema.replication_applier_status_by_worker"
        )
        applied = cur.fetchone()
    status = {
        "configured": row is not None,
        "super_read_only": bool(flags["sro"]),
        "read_only": bool(flags["ro"]),
        "uuid": flags["uuid"],
        "last_applied_commit": applied["last_commit"] if applied else None,
    }
    if row:
        status.update({
            "io_running": row.get("Replica_IO_Running"),
            "sql_running": row.get("Replica_SQL_Running"),
            "seconds_behind": row.get("Seconds_Behind_Source"),
            "source_port": row.get("Source_Port"),
            "io_error": row.get("Last_IO_Error") or "",
            "sql_error": row.get("Last_SQL_Error") or "",
            "retrieved": (row.get("Retrieved_Gtid_Set") or "").replace("\n", ""),
            "executed": (row.get("Executed_Gtid_Set") or "").replace("\n", ""),
        })
    return status


def binary_logs(name):
    with session(name) as cur:
        cur.execute("SHOW BINARY LOGS")
        return [row[0] for row in cur.fetchall()]


def flush_binary_logs(name):
    with session(name) as cur:
        cur.execute("FLUSH BINARY LOGS")


def node_env():
    env = os.environ.copy()
    env["MYSQL_PWD"] = settings.NODE_PASSWORD
    return env


def client_args(name):
    return ["--host", settings.NODE_HOST, "--port", str(node(name)["port"]), "--user", settings.NODE_USER]


def fetch_binlogs(name, files, target_dir):
    target_dir.mkdir(parents=True, exist_ok=True)
    if not files:
        return []
    proc = subprocess.run(
        [mysql_tool("mysqlbinlog"), "--read-from-remote-server", "--raw", *client_args(name),
         f"--result-file={_posix(target_dir)}/", *files],
        capture_output=True, env=node_env(), timeout=600,
    )
    if proc.returncode != 0:
        raise NodeError(proc.stderr.decode("utf-8", "replace").strip()[:2000])
    return [target_dir / f for f in files]


def pipe_sql(name, sql_bytes, binary_mode=False):
    args = [mysql_tool("mysql"), *client_args(name), "--default-character-set=utf8mb4"]
    if binary_mode:
        args.append("--binary-mode")
    proc = subprocess.run(args, input=sql_bytes, capture_output=True, env=node_env(), timeout=3600)
    if proc.returncode != 0:
        raise NodeError(proc.stderr.decode("utf-8", "replace").strip()[:2000])


def overview():
    rows = []
    for name, cfg in settings.MYSQL_NODES.items():
        info = {"name": name, "label": cfg["label"], "port": cfg["port"], "initialized": is_initialized(name),
                "running": False, "status": None, "gtid": "", "error": ""}
        if info["initialized"]:
            info["running"] = is_running(name)
            if info["running"]:
                try:
                    info["status"] = replica_status(name)
                    info["gtid"] = gtid_executed(name)
                except MySQLdb.Error as exc:
                    info["error"] = str(exc)
        rows.append(info)
    return rows

