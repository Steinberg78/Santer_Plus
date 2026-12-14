from django.conf import settings
from django.urls import reverse

MAIN_MENU = [
    ("Accueil", "⌂", "core:home", None),
    ("Tableau de bord", "▦", "core:dashboard", ("dashboard.analytics",)),
    ("Patients", "♙", "clinical:search", ("patient.search",)),
    ("Activité clinique", "▤", "clinical:activity", ("activity.view",)),
    ("Facturation", "₣", "billing:list", ("billing.manage",)),
    ("Nos cliniques", "✚", "core:clinics", None),
]

ADMIN_MENU = [
    ("Utilisateurs", "♟", "accounts:user_list", ("admin.users",)),
    ("Rôles & droits", "♢", "accounts:roles", ("admin.users", "audit.all")),
    ("Sites & référentiels", "⌘", "accounts:sites", ("admin.sites",)),
    ("Journal d'audit", "◉", "audit:list", ("audit.all", "audit.own", "audit.billing")),
    ("Continuité de service", "⟳", "continuity:dashboard", ("continuity.manage",)),
    ("Rapports", "▥", "reports:index", ("reports.aggregated",)),
]


def _menu(user, entries, path):
    items = []
    for label, icon, name, caps in entries:
        if caps and not any(user.can(c) for c in caps):
            continue
        url = reverse(name)
        active = path == url if url == "/" else path.startswith(url)
        items.append({"label": label, "icon": icon, "url": url, "active": active})
    return items


def santeplus(request):
    user = getattr(request, "user", None)
    cluster_state = getattr(request, "cluster", None) or {}
    context = {
        "cluster_mode": cluster_state.get("mode", "normal"),
        "session_idle_seconds": settings.SESSION_COOKIE_AGE,
        "active_site": getattr(request, "active_site", None),
    }
    if user is not None and user.is_authenticated:
        context["main_menu"] = _menu(user, MAIN_MENU, request.path)
        context["admin_menu"] = _menu(user, ADMIN_MENU, request.path)
    return context
