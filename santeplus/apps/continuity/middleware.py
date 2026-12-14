import logging

from django.db import InterfaceError, OperationalError
from django.shortcuts import render

from .cluster import cluster

logger = logging.getLogger("santeplus.cluster")

ALWAYS_ALLOWED_PREFIXES = ("/compte/connexion", "/compte/deconnexion", "/continuite/", "/static/")


class ClusterMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        request.cluster = cluster.snapshot()
        if (
            request.method == "POST"
            and not cluster.is_writable()
            and not request.path.startswith(ALWAYS_ALLOWED_PREFIXES)
        ):
            return self._unavailable(request, read_only=True)
        return self.get_response(request)

    def process_exception(self, request, exception):
        if isinstance(exception, (OperationalError, InterfaceError)):
            logger.error("Erreur base de données sur %s : %s", request.path, exception)
            code = exception.args[0] if exception.args else None
            read_only = code == 1792 or not cluster.is_writable()
            return self._unavailable(request, read_only=read_only, technical=str(exception))
        return None

    def _unavailable(self, request, read_only=False, technical=""):
        return render(
            request,
            "errors/service.html",
            {"read_only": read_only, "mode": request.cluster["mode"], "technical": technical},
            status=503,
        )
