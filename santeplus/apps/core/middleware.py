import hashlib

from django.contrib import messages
from django.contrib.auth import logout
from django.shortcuts import redirect
from django.urls import reverse

from .models import Site

CSP = (
    "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; script-src 'self'; "
    "font-src 'self'; form-action 'self'; frame-ancestors 'none'; base-uri 'self'; object-src 'none'"
)


def user_agent_fingerprint(request):
    return hashlib.sha256(request.META.get("HTTP_USER_AGENT", "").encode()).hexdigest()[:32]


class SecurityHeadersMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        response.setdefault("Content-Security-Policy", CSP)
        response.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
        response.setdefault("Cross-Origin-Opener-Policy", "same-origin")
        if getattr(request, "user", None) is not None and request.user.is_authenticated:
            response["Cache-Control"] = "no-store, private"
            response["Pragma"] = "no-cache"
        return response


class SessionSecurityMiddleware:
    EXEMPT = ("accounts:password_change", "accounts:logout")

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        request.active_site = None
        user = request.user
        if user.is_authenticated:
            if request.session.get("ua") != user_agent_fingerprint(request):
                logout(request)
                messages.warning(request, "Votre session a été fermée par mesure de sécurité. Veuillez vous reconnecter.")
                return redirect("accounts:login")
            site_id = request.session.get("site_id")
            request.active_site = Site.objects.filter(pk=site_id).first() if site_id else user.site
            if user.must_change_password and request.path not in {reverse(n) for n in self.EXEMPT}:
                return redirect("accounts:password_change")
        return self.get_response(request)
