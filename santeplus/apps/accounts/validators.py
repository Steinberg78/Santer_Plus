import re

from django.core.exceptions import ValidationError


class ComplexityValidator:
    rules = (
        (r"[A-Z]", "une majuscule"),
        (r"[a-z]", "une minuscule"),
        (r"\d", "un chiffre"),
        (r"[^A-Za-z0-9]", "un caractère spécial"),
    )

    def validate(self, password, user=None):
        missing = [label for pattern, label in self.rules if not re.search(pattern, password)]
        if missing:
            raise ValidationError(
                "Le mot de passe doit contenir au moins " + ", ".join(missing) + ".",
                code="password_too_simple",
            )

    def get_help_text(self):
        return "Au moins une majuscule, une minuscule, un chiffre et un caractère spécial."
