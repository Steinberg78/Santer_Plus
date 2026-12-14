import os
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent


def load_env_file(path):
    if not path.exists():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


load_env_file(BASE_DIR / ".env")


def env(name, default=None):
    value = os.environ.get(f"SANTEPLUS_{name}")
    return default if value is None or value.strip() == "" else value


def env_bool(name, default=False):
    value = env(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def env_list(name, default=""):
    return [item.strip() for item in env(name, default).split(",") if item.strip()]


TESTING = len(sys.argv) > 1 and sys.argv[1] == "test"

SECRET_KEY = env("SECRET_KEY", "dev-only-9f3c2b7e51a84d0c8e6f1a2b3c4d5e6f-change-me-in-production")
DEBUG = env_bool("DEBUG", True)
ALLOWED_HOSTS = env_list("ALLOWED_HOSTS", "127.0.0.1,localhost")
CSRF_TRUSTED_ORIGINS = env_list("CSRF_TRUSTED_ORIGINS")

INSTALLED_APPS = [
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "django.contrib.humanize",
    "apps.core",
    "apps.accounts",
    "apps.clinical",
    "apps.billing",
    "apps.audit",
    "apps.continuity",
    "apps.reports",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "apps.core.middleware.SecurityHeadersMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "apps.continuity.middleware.ClusterMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.auth.middleware.LoginRequiredMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "apps.core.middleware.SessionSecurityMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"
WSGI_APPLICATION = "config.wsgi.application"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "apps.core.context_processors.santeplus",
            ],
        },
    },
]

REPLICATION_MODE = "logical" if TESTING else env("REPLICATION_MODE", "logical")
NATIVE_REPLICATION = REPLICATION_MODE == "native"

DB_HOST = env("DB_HOST", "127.0.0.1")
DB_PORT = env("DB_PORT", "3306")
DB_USER = env("DB_USER", "root")
DB_PASSWORD = env("DB_PASSWORD", "root")
DB_PRIMARY_NAME = env("DB_PRIMARY", "santeplus_primary")
DB_REPLICA_NAME = env("DB_REPLICA", "santeplus_replica")
DB_OPS_NAME = env("DB_OPS", "santeplus_ops")
DB_RESTORE_TEST_NAME = env("DB_RESTORE_TEST", "santeplus_restore_test")

NODE_HOST = env("NODE_HOST", "127.0.0.1")
NODE_USER = env("NODE_USER", "root")
NODE_PASSWORD = env("NODE_PASSWORD", "root")
NATIVE_DB_NAME = env("NATIVE_DB", "santeplus")
REPLICATION_USER = env("REPL_USER", "sp_repl")
REPLICATION_PASSWORD = env("REPL_PASSWORD", "")
MYSQL_DATA_ROOT = Path(env(
    "MYSQL_DATA_ROOT", str(Path(os.environ.get("LOCALAPPDATA", str(BASE_DIR / "var"))) / "SantePlus" / "mysql")
))
MYSQL_NODES = {
    "a": {"port": int(env("NODE_A_PORT", "3307")), "server_id": 1, "offset": 1, "label": "Nœud A — Douala"},
    "b": {"port": int(env("NODE_B_PORT", "3308")), "server_id": 2, "offset": 2, "label": "Nœud B — Yaoundé"},
    "sandbox": {"port": int(env("SANDBOX_PORT", "3309")), "server_id": 9, "offset": 1, "label": "Bac à sable de restauration"},
}
NODE_FOR_ALIAS = {"default": "a", "replica": "b"}


def mysql_database(name, offset=1, host=None, port=None, user=None, password=None):
    return {
        "ENGINE": "django.db.backends.mysql",
        "NAME": name,
        "USER": user or DB_USER,
        "PASSWORD": password if password is not None else DB_PASSWORD,
        "HOST": host or DB_HOST,
        "PORT": str(port or DB_PORT),
        "CONN_MAX_AGE": 0,
        "OPTIONS": {
            "charset": "utf8mb4",
            "connect_timeout": 3,
            "isolation_level": "read committed",
            "init_command": (
                "SET SESSION sql_mode='STRICT_TRANS_TABLES,NO_ZERO_DATE,NO_ZERO_IN_DATE,ERROR_FOR_DIVISION_BY_ZERO',"
                f" SESSION auto_increment_increment=2, SESSION auto_increment_offset={offset}"
            ),
        },
        "TEST": {"NAME": f"test_{name}", "CHARSET": "utf8mb4", "COLLATION": "utf8mb4_unicode_ci"},
    }


if NATIVE_REPLICATION:
    DATABASES = {
        "default": mysql_database(NATIVE_DB_NAME, 1, NODE_HOST, MYSQL_NODES["a"]["port"], NODE_USER, NODE_PASSWORD),
        "replica": mysql_database(NATIVE_DB_NAME, 2, NODE_HOST, MYSQL_NODES["b"]["port"], NODE_USER, NODE_PASSWORD),
        "ops": mysql_database(DB_OPS_NAME, 1),
    }
else:
    DATABASES = {
        "default": mysql_database(DB_PRIMARY_NAME, offset=1),
        "replica": mysql_database(DB_REPLICA_NAME, offset=2),
        "ops": mysql_database(DB_OPS_NAME, offset=1),
    }
DATABASE_ROUTERS = ["apps.continuity.routers.ClusterRouter"]
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

MYSQL_BIN_DIR = env("MYSQL_BIN_DIR", "")

AUTH_USER_MODEL = "accounts.User"
LOGIN_URL = "accounts:login"
LOGIN_REDIRECT_URL = "core:home"
LOGOUT_REDIRECT_URL = "accounts:login"

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator", "OPTIONS": {"min_length": 10}},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
    {"NAME": "apps.accounts.validators.ComplexityValidator"},
]

REDIS_URL = env("REDIS_URL", "")
if TESTING:
    CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache", "LOCATION": "santeplus-tests"}}
elif REDIS_URL:
    CACHES = {"default": {"BACKEND": "django.core.cache.backends.redis.RedisCache", "LOCATION": REDIS_URL,
                          "KEY_PREFIX": "santeplus"}}
else:
    CACHES = {"default": {"BACKEND": "django.core.cache.backends.db.DatabaseCache", "LOCATION": "sp_cache",
                          "KEY_PREFIX": "santeplus"}}

SESSION_ENGINE = "django.contrib.sessions.backends.cache" if REDIS_URL else "django.contrib.sessions.backends.cached_db"
SESSION_COOKIE_NAME = "sp_session"
SESSION_COOKIE_AGE = int(env("SESSION_IDLE_SECONDS", "900"))
SESSION_SAVE_EVERY_REQUEST = True
SESSION_EXPIRE_AT_BROWSER_CLOSE = True
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"

HTTPS = env_bool("HTTPS", False)
TRUST_PROXY = env_bool("TRUST_PROXY", False)
SESSION_COOKIE_SECURE = HTTPS
CSRF_COOKIE_SECURE = HTTPS
CSRF_COOKIE_HTTPONLY = True
SECURE_SSL_REDIRECT = HTTPS
SILENCED_SYSTEM_CHECKS = ["security.W021"]
SECURE_HSTS_SECONDS = 31536000 if HTTPS else 0
SECURE_HSTS_INCLUDE_SUBDOMAINS = HTTPS
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = "same-origin"
X_FRAME_OPTIONS = "DENY"
if TRUST_PROXY:
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
    USE_X_FORWARDED_HOST = True

LANGUAGE_CODE = "fr-fr"
TIME_ZONE = "Africa/Douala"
USE_I18N = True
USE_TZ = False

STATIC_URL = "static/"
STATICFILES_DIRS = [BASE_DIR / "static"]
STATIC_ROOT = BASE_DIR / "var" / "staticfiles"
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {
        "BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage" if DEBUG or TESTING
        else "whitenoise.storage.CompressedManifestStaticFilesStorage",
    },
}

MESSAGE_STORAGE = "django.contrib.messages.storage.session.SessionStorage"

VAR_DIR = Path(env("VAR_DIR", str(BASE_DIR / "var")))
BACKUP_DIR = Path(env("BACKUP_DIR", str(VAR_DIR / "backups")))
BACKUP_ENCRYPTION_KEY = env("BACKUP_KEY", "")
CLUSTER_STATE_FILE = VAR_DIR / "cluster_state.json"
AUDIT_SPOOL_FILE = VAR_DIR / "audit_spool.jsonl"
LOG_DIR = VAR_DIR / "logs"
LOG_DIR.mkdir(parents=True, exist_ok=True)

EMBEDDED_WORKER = env_bool("EMBEDDED_WORKER", True)
REPLICATION_INTERVAL_SECONDS = int(env("REPLICATION_INTERVAL", "5"))
REPLICATION_LAG_ALERT_SECONDS = int(env("REPLICATION_LAG_ALERT", "60"))
RPO_TARGET_SECONDS = 15 * 60
RTO_TARGET_SECONDS = 2 * 60 * 60

LOGIN_MAX_FAILURES = 5
LOGIN_LOCK_MINUTES = 15
LOGIN_IP_MAX_ATTEMPTS = 30
PATIENT_SEARCH_LIMIT = 25
ACCESS_JUSTIFICATION_HOURS = 8

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {"plain": {"format": "%(asctime)s %(levelname)s %(name)s %(message)s"}},
    "handlers": {
        "console": {"class": "logging.StreamHandler", "formatter": "plain"},
        "file": {
            "class": "logging.handlers.RotatingFileHandler", "formatter": "plain",
            "filename": str(LOG_DIR / "santeplus.log"), "maxBytes": 5 * 1024 * 1024, "backupCount": 10,
            "encoding": "utf-8", "delay": True,
        },
    },
    "loggers": {
        "santeplus": {"handlers": ["console", "file"], "level": "INFO"},
        "django.request": {"handlers": ["file"], "level": "WARNING"},
        "waitress": {"handlers": ["console", "file"], "level": "INFO", "propagate": False},
    },
}

TEST_RUNNER = "config.test_runner.SantePlusTestRunner"
