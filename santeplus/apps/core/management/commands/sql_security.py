from pathlib import Path

from django.conf import settings
from django.core.management import BaseCommand

from apps.continuity.cluster import replication_context
from apps.core import sqlsecurity


class Command(BaseCommand):
    help = "Applique les vues, déclencheurs, rôles et privilèges SQL ; teste ou exporte la configuration."

    def add_arguments(self, parser):
        parser.add_argument("--test", action="store_true", help="Exécute la matrice de tests de privilèges.")
        parser.add_argument("--export", metavar="FICHIER", help="Écrit le script SQL équivalent dans un fichier.")

    def handle(self, *args, **options):
        if options["export"]:
            self.export(Path(options["export"]))
            return
        if not options["test"]:
            with replication_context(applying=False, writer=True):
                for alias in ("default", "replica"):
                    sqlsecurity.apply_schema_objects(alias)
            count = sqlsecurity.apply_roles()
            self.stdout.write(self.style.SUCCESS(f"Sécurité SQL appliquée ({count} instructions de privilèges)."))
            return
        results = sqlsecurity.run_privilege_tests()
        for r in results:
            mark = self.style.SUCCESS("OK ") if r["ok"] else self.style.ERROR("KO ")
            verdict = "autorisé" if r["allowed"] else "refusé"
            self.stdout.write(f"{mark} {r['role']:<22} {r['label']:<55} → {verdict}")
        passed = sum(r["ok"] for r in results)
        self.stdout.write(f"{passed}/{len(results)} contrôles conformes.")

    def export(self, path):
        db = settings.DATABASES["default"]["NAME"]
        from django.db import connection

        with connection.cursor() as cursor:
            cursor.execute("SELECT TABLE_NAME FROM information_schema.TABLES WHERE TABLE_SCHEMA = %s AND TABLE_TYPE = 'BASE TABLE'", [db])
            tables = [row[0] for row in cursor.fetchall()]
        lines = [f"-- Santé Plus : sécurité SQL de la base {db}", f"USE `{db}`;", "", "-- Journal d'audit en ajout seul"]
        lines += [s + ";" for s in sqlsecurity.TRIGGERS]
        lines += ["", "-- Vues restreintes"] + [" ".join(v.split()) + ";" for v in sqlsecurity.VIEWS]
        lines += ["", "-- Rôles"] + [f"CREATE ROLE IF NOT EXISTS {r};" for r in sqlsecurity.ROLES]
        lines += ["", "-- Privilèges (GRANT / REVOKE)"] + [g + ";" for g in sqlsecurity.grants(db, tables)]
        lines += ["", "-- Exemple de compte nominatif d'exploitation",
                  "-- CREATE USER 'prenom.nom'@'10.0.%' IDENTIFIED BY '<mot de passe robuste>' PASSWORD EXPIRE INTERVAL 90 DAY FAILED_LOGIN_ATTEMPTS 5 PASSWORD_LOCK_TIME 1;",
                  "-- GRANT sp_role_direction TO 'prenom.nom'@'10.0.%'; SET DEFAULT ROLE sp_role_direction TO 'prenom.nom'@'10.0.%';"]
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        self.stdout.write(self.style.SUCCESS(f"Script écrit : {path}"))
