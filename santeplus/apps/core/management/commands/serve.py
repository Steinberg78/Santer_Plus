from django.conf import settings
from django.core.management import BaseCommand, call_command


class Command(BaseCommand):
    help = "Sert l'application en production avec waitress (WSGI multi-thread) et le worker de continuité."

    def add_arguments(self, parser):
        parser.add_argument("--host", default="127.0.0.1")
        parser.add_argument("--port", type=int, default=8000)
        parser.add_argument("--threads", type=int, default=8)
        parser.add_argument("--no-worker", action="store_true", help="Le worker tourne dans un service séparé (run_worker).")

    def handle(self, *args, **options):
        from waitress import serve

        from config.wsgi import application

        if settings.DEBUG:
            self.stdout.write(self.style.WARNING("DEBUG est actif : définissez SANTEPLUS_DEBUG=0 en production."))
        else:
            call_command("collectstatic", interactive=False, verbosity=0)
        if settings.EMBEDDED_WORKER and not options["no_worker"]:
            from apps.continuity.worker import start_embedded

            start_embedded()
        proxy = {}
        if settings.TRUST_PROXY:
            proxy = {
                "trusted_proxy": "127.0.0.1",
                "trusted_proxy_headers": {"x-forwarded-for", "x-forwarded-proto", "x-forwarded-host"},
                "clear_untrusted_proxy_headers": True,
            }
        mode = "réplication native" if settings.NATIVE_REPLICATION else "réplication logique"
        self.stdout.write(self.style.SUCCESS(
            f"Santé Plus servi sur http://{options['host']}:{options['port']} ({options['threads']} threads, {mode})"
        ))
        serve(application, host=options["host"], port=options["port"], threads=options["threads"],
              ident="SantePlus", url_scheme="https" if settings.HTTPS else "http", **proxy)
