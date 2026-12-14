import MySQLdb
from django.conf import settings
from django.core.management import BaseCommand, CommandError, call_command
from django.db import connections

from apps.continuity.cluster import OPS, PRIMARY, REPLICA, cluster, replication_context


def server_connection(alias):
    db = settings.DATABASES[alias]
    return MySQLdb.connect(host=db["HOST"] or "127.0.0.1", port=int(db["PORT"] or 3306), user=db["USER"],
                           passwd=db["PASSWORD"], charset="utf8mb4", autocommit=True)


class Command(BaseCommand):
    help = "Crée les bases, applique migrations, sécurité SQL et données de démonstration (modes logique et natif)."

    def add_arguments(self, parser):
        parser.add_argument("--reset", action="store_true", help="Supprime et recrée les bases (données perdues).")
        parser.add_argument("--no-demo", action="store_true", help="N'insère pas les données fictives de démonstration.")

    def handle(self, *args, **options):
        native = settings.NATIVE_REPLICATION
        managed = [PRIMARY, OPS] if native else [PRIMARY, REPLICA, OPS]
        try:
            for alias in managed:
                name = settings.DATABASES[alias]["NAME"]
                conn = server_connection(alias)
                cur = conn.cursor()
                if options["reset"]:
                    cur.execute(f"DROP DATABASE IF EXISTS `{name}`")
                    if alias == OPS and not native:
                        cur.execute(f"DROP DATABASE IF EXISTS `{settings.DB_RESTORE_TEST_NAME}`")
                cur.execute(f"CREATE DATABASE IF NOT EXISTS `{name}` CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci")
                conn.close()
        except MySQLdb.Error as exc:
            raise CommandError(f"Connexion MySQL impossible : {exc}") from exc
        if options["reset"]:
            for path in (settings.CLUSTER_STATE_FILE, settings.AUDIT_SPOOL_FILE):
                if path.exists():
                    path.unlink()
        cluster.reset()
        mode = "réplication native GTID (nœuds A/B)" if native else "réplication logique (instance unique)"
        self.stdout.write(self.style.SUCCESS(f"Bases prêtes — {mode}"))

        if native:
            self._wait_replica_database()
        for alias in managed:
            self.stdout.write(f"Migrations sur « {alias} »…")
            with replication_context(applying=False, writer=True):
                call_command("migrate", database=alias, interactive=False, verbosity=0)
        call_command("createcachetable", database=OPS, verbosity=0)

        from apps.continuity.replication import apply_pending, consistency_check
        from apps.core.sqlsecurity import apply_roles, apply_schema_objects

        with replication_context(applying=False, writer=True):
            for alias in ([PRIMARY] if native else [PRIMARY, REPLICA]):
                apply_schema_objects(alias)
        self.stdout.write(self.style.SUCCESS("Déclencheurs d'audit et vues restreintes créés."))
        count = apply_roles()
        self.stdout.write(self.style.SUCCESS(f"Rôles SQL et privilèges appliqués ({count} instructions)."))

        from apps.core.models import Site

        if not Site.objects.using(PRIMARY).exists():
            call_command("seed_demo", minimal=options["no_demo"])

        if native:
            from apps.continuity import nodes, native as native_ops

            if not nodes.wait_for_gtids(native_ops.REPLICA_NODE, nodes.gtid_executed(native_ops.PRIMARY_NODE), 120):
                raise CommandError("Le nœud B n'a pas rattrapé le nœud A.")
        else:
            result = apply_pending(limit=1_000_000, actor="initialisation")
            if result["error"]:
                raise CommandError(result["error"])
        check = consistency_check()
        if not check["ok"]:
            raise CommandError("Primaire et réplique divergent après l'initialisation.")
        self.stdout.write(self.style.SUCCESS("Réplique synchronisée : contenu identique au primaire (volumétrie et sommes de contrôle)."))
        connections.close_all()

    def _wait_replica_database(self):
        import time

        name = settings.DATABASES[REPLICA]["NAME"]
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            conn = server_connection(REPLICA)
            cur = conn.cursor()
            cur.execute("SELECT COUNT(*) FROM information_schema.SCHEMATA WHERE SCHEMA_NAME = %s", [name])
            found = cur.fetchone()[0]
            conn.close()
            if found:
                return
            time.sleep(0.5)
        raise CommandError("La base applicative n'a pas été répliquée sur le nœud B.")
