import os
import secrets
import shutil
import subprocess
import sys

from django.conf import settings
from django.core.management import BaseCommand, CommandError

from apps.continuity import nodes


def update_env_file(values):
    path = settings.BASE_DIR / ".env"
    lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
    seen = set()
    for index, line in enumerate(lines):
        key = line.split("=", 1)[0].strip()
        if key in values:
            lines[index] = f"{key}={values[key]}"
            seen.add(key)
    lines += [f"{k}={v}" for k, v in values.items() if k not in seen]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


class Command(BaseCommand):
    help = "Gère les instances MySQL du mode réplication native (nœud A, nœud B, bac à sable)."

    def add_arguments(self, parser):
        parser.add_argument("action", choices=["setup", "start", "stop", "status", "stop-sandbox"])
        parser.add_argument("--reset", action="store_true", help="Avec setup : supprime les instances existantes.")
        parser.add_argument("--no-init", action="store_true", help="Avec setup : n'initialise pas la base applicative.")

    def handle(self, *args, **options):
        getattr(self, options["action"].replace("-", "_"))(options)

    def setup(self, options):
        if options["reset"]:
            for name in settings.MYSQL_NODES:
                if nodes.is_initialized(name):
                    try:
                        nodes.stop(name)
                    except Exception:
                        nodes.kill(name)
                shutil.rmtree(nodes.node_dir(name), ignore_errors=True)
            self.stdout.write(self.style.WARNING(f"Instances supprimées dans {settings.MYSQL_DATA_ROOT}"))
        if not settings.REPLICATION_PASSWORD:
            settings.REPLICATION_PASSWORD = secrets.token_urlsafe(24)
        update_env_file({
            "SANTEPLUS_REPLICATION_MODE": "native",
            "SANTEPLUS_REPL_PASSWORD": settings.REPLICATION_PASSWORD,
        })
        from apps.continuity import native

        native.bootstrap(stdout=self.stdout.write)
        self.stdout.write(self.style.SUCCESS("Mode réplication native activé dans .env"))
        if not options["no_init"]:
            env = os.environ.copy()
            env["SANTEPLUS_REPLICATION_MODE"] = "native"
            env["SANTEPLUS_REPL_PASSWORD"] = settings.REPLICATION_PASSWORD
            code = subprocess.call([sys.executable, str(settings.BASE_DIR / "manage.py"), "init_santeplus", "--reset"], env=env)
            if code:
                raise CommandError("Initialisation applicative en échec.")

    def start(self, options):
        self._require_native()
        from apps.continuity import native

        native.restore_roles(stdout=self.stdout.write)

    def stop(self, options):
        for name in settings.MYSQL_NODES:
            if nodes.is_initialized(name) and nodes.stop(name):
                self.stdout.write(f"Nœud {name} arrêté.")

    def stop_sandbox(self, options):
        nodes.stop("sandbox")

    def status(self, options):
        for info in nodes.overview():
            st = info["status"] or {}
            role = "réplique" if st.get("configured") else ("lecture seule" if st.get("super_read_only") else "primaire")
            state = "en marche" if info["running"] else ("arrêté" if info["initialized"] else "non initialisé")
            line = f"{info['name']:<8} port {info['port']}  {state:<15}"
            if info["running"]:
                line += f" {role:<14} GTID {info['gtid'][:60]}"
                if st.get("configured"):
                    line += f"  IO={st['io_running']} SQL={st['sql_running']} retard={st['seconds_behind']}"
            self.stdout.write(line)

    def _require_native(self):
        if not settings.NATIVE_REPLICATION:
            raise CommandError("Le mode natif n'est pas activé : lancez d'abord « mysql_cluster setup ».")
