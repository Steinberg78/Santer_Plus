from django import template

register = template.Library()


@register.filter
def fcfa(value):
    try:
        number = int(value or 0)
    except (TypeError, ValueError):
        return value
    return f"{number:,}".replace(",", "\u202f") + " FCFA"


@register.filter
def thousands(value):
    try:
        return f"{int(value or 0):,}".replace(",", "\u202f")
    except (TypeError, ValueError):
        return value


@register.filter
def duration(seconds):
    try:
        seconds = float(seconds)
    except (TypeError, ValueError):
        return "—"
    if seconds < 1:
        return f"{seconds * 1000:.0f} ms"
    if seconds < 60:
        return f"{seconds:.1f} s"
    minutes, sec = divmod(int(round(seconds)), 60)
    if minutes < 60:
        return f"{minutes} min {sec:02d} s"
    hours, minutes = divmod(minutes, 60)
    return f"{hours} h {minutes:02d} min"


@register.filter
def filesize(value):
    try:
        value = float(value)
    except (TypeError, ValueError):
        return "—"
    for unit in ("o", "Ko", "Mo", "Go"):
        if value < 1024:
            return f"{value:.0f} {unit}" if unit == "o" else f"{value:.1f} {unit}"
        value /= 1024
    return f"{value:.1f} To"


@register.filter
def get_item(mapping, key):
    try:
        return mapping.get(key)
    except AttributeError:
        return None


@register.filter
def can(user, capability):
    return user.can(capability)


@register.filter
def status_css(value):
    return {
        "en_cours": "pending", "realise": "secure", "cloture": "done", "sortie": "done",
        "emise": "pending", "partielle": "pending", "payee": "done", "annulee": "blocked",
        "succes": "done", "refus": "blocked", "echec": "blocked",
        "success": "done", "failed": "blocked", "running": "pending", "purged": "neutral",
        "completed": "done", "cancelled": "neutral",
    }.get(value, "secure")


@register.filter
def within(value, limit):
    try:
        return float(value) <= float(limit)
    except (TypeError, ValueError):
        return False


@register.inclusion_tag("partials/field.html")
def field(bound_field, css=""):
    return {"field": bound_field, "css": css}


@register.filter
def cell(value):
    from datetime import date, datetime

    if value is None:
        return "—"
    if isinstance(value, datetime):
        return value.strftime("%d/%m/%Y %H:%M")
    if isinstance(value, date):
        return value.strftime("%d/%m/%Y")
    return value
