from django.core.management import BaseCommand, CommandError

from apps.continuity import backups
from apps.continuity.models import BackupRecord


class Command(BaseCommand):
    help = "Sauvegarde complète (mysqldump chiffré) ou incrémentale (journal), avec test de restauration optionnel."

    def add_arguments(self, parser):
        parser.add_argument("--incremental", action="store_true")
        parser.add_argument("--restore-test", action="store_true", help="Restaure la sauvegarde dans une base isolée et compare.")

    def handle(self, *args, **options):
        record = (backups.run_incremental_backup if options["incremental"] else backups.run_full_backup)(actor="cli")
        self.stdout.write(f"{record.get_kind_display()} #{record.pk} : {record.get_status_display()} — {record.message}")
        if record.status != BackupRecord.Status.SUCCESS:
            raise CommandError("Sauvegarde en échec.")
        self.stdout.write(f"Fichier : {record.file_path} ({record.size_bytes} octets, SHA-256 {record.sha256})")
        if options["restore_test"] and not options["incremental"]:
            test = backups.restore_test(record, "cli")
            self.stdout.write(f"Test de restauration #{test.pk} : {test.get_status_display()} — {test.message} ({test.duration_seconds} s)")
