"""Settings. Everything that varies between installations comes from the environment."""

import os
import secrets
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent


def env_list(name: str, default: str) -> list[str]:
    return [item.strip() for item in os.environ.get(name, default).split(",") if item.strip()]


def env_bool(name: str, default: bool) -> bool:
    return os.environ.get(name, str(default)).strip().lower() in {"1", "true", "yes", "on"}


# --- Banco -----------------------------------------------------------------
BANCO_HOME = Path(os.environ.get("BANCO_HOME", "~/.banco")).expanduser().resolve()
BANCO_HOME.mkdir(parents=True, exist_ok=True, mode=0o700)
# It may exist already, made by the launcher or by hand: sessions and conversations are inside.
if BANCO_HOME.stat().st_mode & 0o077:
    BANCO_HOME.chmod(0o700)
BANCO_MAX_SESSIONS = int(os.environ.get("BANCO_MAX_SESSIONS", "4"))
BANCO_AUTO_RESUME = env_bool("BANCO_AUTO_RESUME", True)
# After a crash the old agent processes need a few seconds to notice and exit.
BANCO_RESUME_DELAY = float(os.environ.get("BANCO_RESUME_DELAY", "6"))
BANCO_CLAUDE_CLI = os.environ.get("BANCO_CLAUDE_CLI") or None
BANCO_IDE_COMMAND = os.environ.get("BANCO_IDE_COMMAND", "")
# A Chromium-based browser for the agents. Empty means: look for an installed one.
BANCO_BROWSER = os.environ.get("BANCO_BROWSER", "")
BANCO_BROWSER_FLAGS = os.environ.get("BANCO_BROWSER_FLAGS", "").split()
BANCO_CHECK_TIMEOUT = int(os.environ.get("BANCO_CHECK_TIMEOUT", "900"))


# Claude Code prefers these variables over the subscription login. Banco sets them itself, only
# for the providers that need them, so a key left in the shell never causes surprise charges.
for variable in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_BASE_URL"):
    os.environ.pop(variable, None)


def load_secret_key() -> str:
    """Return the key from the environment, or create one that survives restarts."""
    if key := os.environ.get("BANCO_SECRET_KEY"):
        return key
    path = BANCO_HOME / "secret_key"
    if not path.exists():
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(descriptor, "w") as handle:
            handle.write(secrets.token_urlsafe(64))
    return path.read_text().strip()


# --- Django ----------------------------------------------------------------
SECRET_KEY = load_secret_key()
DEBUG = env_bool("BANCO_DEBUG", False)
ALLOWED_HOSTS = env_list("BANCO_ALLOWED_HOSTS", "localhost,127.0.0.1,[::1]")
CSRF_TRUSTED_ORIGINS = env_list("BANCO_TRUSTED_ORIGINS", "")

INSTALLED_APPS = [
    "daphne",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.staticfiles",
    "rest_framework",
    "channels",
    "workbench",
]
MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.middleware.csp.ContentSecurityPolicyMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.locale.LocaleMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]
ROOT_URLCONF = "config.urls"
ASGI_APPLICATION = "config.asgi.application"
TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "workbench" / "web"],
        "OPTIONS": {"context_processors": ["django.template.context_processors.request"]},
    }
]
DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": BANCO_HOME / "banco.sqlite3",
        "OPTIONS": {
            "timeout": 20,
            "transaction_mode": "IMMEDIATE",
            "init_command": "PRAGMA journal_mode=WAL; PRAGMA synchronous=NORMAL;",
        },
        "TEST": {"NAME": BANCO_HOME / "test.sqlite3"},
    }
}
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
AUTH_PASSWORD_VALIDATORS = [
    {
        "NAME": "django.contrib.auth.password_validation.MinimumLengthValidator",
        "OPTIONS": {"min_length": 10},
    },
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
]
LANGUAGE_CODE = "en"
LANGUAGES = [
    ("en", "English"),
    ("it", "Italiano"),
    ("fr", "Français"),
    ("es", "Español"),
    ("de", "Deutsch"),
]
# The interface writes it at every load, so the language of the browser never decides.
LANGUAGE_COOKIE_NAME = "banco_language"
LOCALE_PATHS = [BASE_DIR / "workbench" / "locale"]
TIME_ZONE = os.environ.get("TZ") or "Europe/Rome"
USE_TZ = True
STATIC_URL = "static/"
STATIC_ROOT = BANCO_HOME / "static"
STATIC_ROOT.mkdir(exist_ok=True)
STATICFILES_DIRS = [path for path in [BASE_DIR / "workbench" / "web"] if path.exists()]
WHITENOISE_USE_FINDERS = True

MAX_FILE_BYTES = 1_500_000  # The editor opens a file up to here, and says 1.5 MB.
# What opens can be saved. A save sends the text and the one it replaces, and JSON writes a control
# character, one byte, with six ("\u0001"). The rest is for the path and the names of the fields.
# Django has one limit for every route, so this one also holds where there is no login yet.
DATA_UPLOAD_MAX_MEMORY_SIZE = 2 * 6 * MAX_FILE_BYTES + 100_000

REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": ["rest_framework.authentication.SessionAuthentication"],
    "DEFAULT_PERMISSION_CLASSES": ["rest_framework.permissions.IsAuthenticated"],
    "DEFAULT_RENDERER_CLASSES": ["rest_framework.renderers.JSONRenderer"],
    "DEFAULT_PARSER_CLASSES": ["rest_framework.parsers.JSONParser"],
    "DEFAULT_THROTTLE_RATES": {"login": "10/min"},
    # Whoever tries passwords also chooses X-Forwarded-For: count by the real address.
    # Behind a proxy or a tunnel everybody has the same one, and shares the ten tries.
    "NUM_PROXIES": 0,
    "EXCEPTION_HANDLER": "workbench.errors.exception_handler",
}

# The app gives shell access: keep cookies strict, and secure behind HTTPS.
HTTPS = env_bool("BANCO_HTTPS", False)
# Whoever has an account can run commands here. Without BANCO_SIGNUP only the first account can be
# made, and only while Banco serves this machine alone: every program and user of the machine can
# reach the page. The view also refuses requests that come from elsewhere or through a proxy.
BANCO_SIGNUP = env_bool("BANCO_SIGNUP", False)
BANCO_FIRST_SIGNUP = env_bool(
    "BANCO_SIGNUP",
    not HTTPS and os.environ.get("BANCO_HOST", "127.0.0.1") in {"127.0.0.1", "localhost", "::1"},
)
SESSION_COOKIE_NAME = "banco_session"
SESSION_COOKIE_SAMESITE = "Strict"
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SECURE = HTTPS
CSRF_COOKIE_NAME = "banco_csrf"
CSRF_COOKIE_SAMESITE = "Strict"
CSRF_COOKIE_SECURE = HTTPS
X_FRAME_OPTIONS = "DENY"
SECURE_CSP = {
    "default-src": ["'self'"],
    "style-src": ["'self'", "'unsafe-inline'"],
    "img-src": ["'self'", "data:", "blob:"],
    "worker-src": ["'self'", "blob:"],
    "font-src": ["'self'", "data:"],
    "connect-src": ["'self'", "ws:", "wss:"],
    "frame-ancestors": ["'none'"],
    "base-uri": ["'none'"],
    "form-action": ["'self'"],
}
if HTTPS:
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {"line": {"format": "{asctime} {levelname} {name}: {message}", "style": "{"}},
    "handlers": {"console": {"class": "logging.StreamHandler", "formatter": "line"}},
    "root": {"handlers": ["console"], "level": os.environ.get("BANCO_LOG_LEVEL", "INFO")},
    "loggers": {"daphne": {"level": "WARNING"}, "httpx": {"level": "WARNING"}},
}
