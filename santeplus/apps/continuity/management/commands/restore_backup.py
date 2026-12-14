from datetime import datetime

from django.conf import settings
from django.core.management import BaseCommand, CommandError

from apps.continuity import backups
from apps.continuity.models import BackupRecord


class Command(BaseCommand):
    help = "Restaure une sauvegarde complète, ou l'état à une date précise (--pitr), dans un environnement isolé."

    def add_arguments(self, parser):
        parser.add_argument("backup_id", type=int, nargs="?")
        parser.add_argument("--pitr", metavar="AAAA-MM-JJ HH:MM:SS", help="Restauration à une date (point-in-time).")
        parser.add_argument("--database", help="Mode logique : base cible (elle sera recréée).")
        parser.add_argument("--yes", action="store_true", help="Confirme l'écrasement d'une base en service.")

    def handle(self, *args, **options):
        if options["pitr"]:
            try:
                target = datetime.fromisoformat(options["pitr"])
            except ValueError as exc:
                raise CommandError("Date invalide : utilisez AAAA-MM-JJ HH:MM:SS.") from exc
            record = backups.point_in_time_restore(target, "cli")
            self.stdout.write(f"{record.get_status_display()} — {record.message}")
            if record.status != BackupRecord.Status.SUCCESS:
                raise CommandError("Restauration à une date en échec.")
            return
        record = BackupRecord.objects.filter(pk=options["backup_id"], kind=BackupRecord.Kind.FULL).first()
        if record is None:
            raise CommandError("Sauvegarde complète introuvable.")
        raw = backups.read_decrypted(record)
        if settings.NATIVE_REPLICATION:
            from apps.continuity import nodes

            backups.prepare_sandbox()
            nodes.pipe_sql(backups.SANDBOX, raw)
            port = settings.MYSQL_NODES[backups.SANDBOX]["port"]
            self.stdout.write(self.style.SUCCESS(
                f"Sauvegarde #{record.pk} restaurée sur le bac à sable {settings.NODE_HOST}:{port} "
                f"(base {settings.NATIVE_DB_NAME}). Pour reconstruire un nœud : « Reconstruire la réplique »."
            ))
            return
        target = options["database"]
        if not target:
            raise CommandError("Précisez --database en mode logique.")
        live = {settings.DATABASES[a]["NAME"] for a in ("default", "replica", "ops")}
        if target in live and not options["yes"]:
            raise CommandError(f"« {target} » est une base en service : ajoutez --yes après avoir arrêté l'application.")
        backups.restore_into(raw, target)
        self.stdout.write(self.style.SUCCESS(f"Sauvegarde #{record.pk} restaurée dans « {target} »."))
