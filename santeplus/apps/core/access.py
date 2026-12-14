from datetime import datetime, timedelta
from functools import wraps

from django.conf import settings
from django.core.exceptions import PermissionDenied

from apps.audit.models import AuditEvent
from apps.audit.services import log_event

JUSTIFICATION_KEY = "sp_justified"


def deny(request, capability, *, object_type="", object_id="", patient=None, reason=""):
    log_event(
        request, AuditEvent.Action.REFUS, object_type=object_type, object_id=object_id, patient=patient,
        resultat=AuditEvent.Resultat.REFUS,
        details=reason or f"Habilitation requise : {capability}. Chemin : {request.path}",
    )
    raise PermissionDenied(reason or "Accès non autorisé pour votre profil.")


def ensure(request, capability, **context):
    if not request.user.can(capability):
        deny(request, capability, **context)


def ensure_any(request, *capabilities, **context):
    if not any(request.user.can(c) for c in capabilities):
        deny(request, " | ".join(capabilities), **context)


def require(*capabilities):
    def decorator(view):
        @wraps(view)
        def wrapper(request, *args, **kwargs):
            ensure_any(request, *capabilities)
            return view(request, *args, **kwargs)

        return wrapper

    return decorator


def is_justified(request, patient):
    grants = request.session.get(JUSTIFICATION_KEY, {})
    stamp = grants.get(patient.identifiant)
    if not stamp:
        return False
    granted = datetime.fromisoformat(stamp["at"])
    return datetime.now() - granted < timedelta(hours=settings.ACCESS_JUSTIFICATION_HOURS)


def grant_justification(request, patient, motif):
    grants = request.session.get(JUSTIFICATION_KEY, {})
    grants[patient.identifiant] = {"at": datetime.now().isoformat(), "motif": motif}
    request.session[JUSTIFICATION_KEY] = grants


def justification_motif(request, patient):
    return request.session.get(JUSTIFICATION_KEY, {}).get(patient.identifiant, {}).get("motif", "")
