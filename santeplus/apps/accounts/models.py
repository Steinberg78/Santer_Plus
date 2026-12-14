from datetime import timedelta

from django.conf import settings
from django.contrib.auth.models import AbstractUser, UserManager
from django.db import models
from django.utils import timezone

from apps.core.models import Site
from apps.core.roles import Role, capabilities_for


class PersonnelManager(UserManager):
    def create_superuser(self, username, email=None, password=None, **extra_fields):
        extra_fields.setdefault("role", Role.ADMIN)
        if "site" not in extra_fields and "site_id" not in extra_fields:
            extra_fields["site"] = Site.objects.order_by("id").first()
        return super().create_superuser(username, email, password, **extra_fields)


class User(AbstractUser):
    role = models.CharField("rôle", max_length=20, choices=Role.choices)
    site = models.ForeignKey(Site, verbose_name="site de rattachement", on_delete=models.PROTECT, related_name="personnel")
    fonction = models.CharField(max_length=120, blank=True)
    telephone = models.CharField("téléphone", max_length=30, blank=True)
    failed_login_attempts = models.PositiveSmallIntegerField(default=0)
    locked_until = models.DateTimeField(null=True, blank=True)
    must_change_password = models.BooleanField(default=True)
    password_changed_at = models.DateTimeField(null=True, blank=True)
    totp_secret = models.CharField(max_length=64, blank=True)
    totp_enabled = models.BooleanField("double authentification", default=False)
    deactivated_at = models.DateTimeField(null=True, blank=True)
    deactivated_by = models.CharField(max_length=150, blank=True)

    REQUIRED_FIELDS = ["email"]
    objects = PersonnelManager()

    class Meta:
        db_table = "personnel"
        ordering = ["last_name", "first_name"]
        verbose_name = "membre du personnel"

    def __str__(self):
        return self.display_name

    @property
    def display_name(self):
        initial = f"{self.first_name[:1]}." if self.first_name else ""
        name = f"{initial} {self.last_name}".strip() or self.username
        if self.role == Role.MEDECIN:
            return f"Dr. {name}"
        return name

    @property
    def initials(self):
        value = f"{self.first_name[:1]}{self.last_name[:1]}".upper()
        return value or self.username[:2].upper()

    @property
    def capabilities(self):
        return capabilities_for(self.role)

    def can(self, capability):
        from apps.core.roles import has_capability

        return has_capability(self, capability)

    @property
    def is_locked(self):
        return bool(self.locked_until and self.locked_until > timezone.now())

    @property
    def is_privileged(self):
        return self.role in (Role.ADMIN, Role.DIRECTION)

    def register_failure(self):
        self.failed_login_attempts += 1
        locked = False
        if self.failed_login_attempts >= settings.LOGIN_MAX_FAILURES:
            self.locked_until = timezone.now() + timedelta(minutes=settings.LOGIN_LOCK_MINUTES)
            self.failed_login_attempts = 0
            locked = True
        self.save(update_fields=["failed_login_attempts", "locked_until"])
        return locked

    def register_success(self):
        self.failed_login_attempts = 0
        self.locked_until = None
        self.last_login = timezone.now()
        self.save(update_fields=["failed_login_attempts", "locked_until", "last_login"])

    @property
    def inactive_days(self):
        reference = self.last_login or self.date_joined
        return (timezone.now() - reference).days
