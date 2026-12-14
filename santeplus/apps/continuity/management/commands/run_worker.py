from django.conf import settings
from django.core.management import BaseCommand

from apps.continuity import worker


class Command(BaseCommand):
    help = "Applique en continu le journal de réplication et exécute les sauvegardes planifiées."

    def add_arguments(self, parser):
        parser.add_argument("--interval", type=int, default=settings.REPLICATION_INTERVAL_SECONDS)
        parser.add_argument("--once", action="store_true", help="Exécute un seul cycle puis s'arrête.")

    def handle(self, *args, **options):
        self.stdout.write(f"Worker Santé Plus démarré (intervalle {options['interval']} s). Ctrl+C pour arrêter.")
        try:
            worker.loop(interval=options["interval"], once=options["once"])
        except KeyboardInterrupt:
            self.stdout.write("Arrêt du worker.")
