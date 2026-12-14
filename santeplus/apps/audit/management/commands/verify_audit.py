from django.core.management import BaseCommand, CommandError

from apps.audit.services import verify_chain


class Command(BaseCommand):
    help = "Vérifie l'intégrité du chaînage cryptographique du journal d'audit."

    def add_arguments(self, parser):
        parser.add_argument("--database", default=None, help="Alias de base (default, replica).")

    def handle(self, *args, **options):
        result = verify_chain(using=options["database"])
        self.stdout.write(f"{result['total']} événements, {len(result['altered'])} altéré(s), "
                          f"{len(result['orphans'])} rupture(s), {result['forks']} embranchement(s) de bascule.")
        if not result["ok"]:
            raise CommandError(f"Journal compromis : altérés {result['altered'][:10]}, ruptures {result['orphans'][:10]}")
        self.stdout.write(self.style.SUCCESS("Chaîne d'intégrité valide."))
