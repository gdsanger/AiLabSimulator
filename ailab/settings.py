import getpass
import os
from pathlib import Path

from django.core.management.utils import get_random_secret_key
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")

# Leere Einträge in der .env zählen als nicht gesetzt, sonst hält das SDK sie für einen Schlüssel.
if not os.environ.get("ANTHROPIC_API_KEY"):
    os.environ.pop("ANTHROPIC_API_KEY", None)

# Das Labor läuft nur lokal und hat keine Anmeldung. Nicht ins Netz stellen.
SECRET_KEY = os.environ.get("DJANGO_SECRET_KEY") or get_random_secret_key()
DEBUG = os.environ.get("DJANGO_DEBUG", "1") == "1"
ALLOWED_HOSTS = ["localhost", "127.0.0.1", "[::1]"]

INSTALLED_APPS = [
    "django.contrib.contenttypes",
    "django.contrib.messages",
    "django.contrib.sessions",
    "django.contrib.staticfiles",
    "django.contrib.postgres",
    "lab",
]
MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]
ROOT_URLCONF = "ailab.urls"
WSGI_APPLICATION = "ailab.wsgi.application"
TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.messages.context_processors.messages",
                "lab.context.lab_status",
            ]
        },
    }
]
DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": os.environ.get("POSTGRES_DB") or "ailab",
        "USER": os.environ.get("POSTGRES_USER") or getpass.getuser(),
        "PASSWORD": os.environ.get("POSTGRES_PASSWORD", ""),
        "HOST": os.environ.get("POSTGRES_HOST") or "localhost",
        "PORT": os.environ.get("POSTGRES_PORT") or "5432",
    }
}
MESSAGE_STORAGE = "django.contrib.messages.storage.cookie.CookieStorage"
SESSION_ENGINE = "django.contrib.sessions.backends.signed_cookies"
LANGUAGE_CODE = "de"
TIME_ZONE = "Europe/Berlin"
USE_I18N = True
USE_TZ = True
STATIC_URL = "static/"
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

OLLAMA_URL = (os.environ.get("OLLAMA_URL") or "http://localhost:11434").rstrip("/")
OLLAMA_EMBED_MODEL = os.environ.get("OLLAMA_EMBED_MODEL", "")

# Preise in US-Dollar je Million Tokens: Eingabe, Ausgabe, Lesen aus dem Cache.
# Schreiben in den Cache kostet das 1,25-fache der Eingabe. Stand Dezember 2026,
# aktuelle Preise: https://platform.claude.com/docs/en/about-claude/pricing
# Haiku gilt bis 100.000 Tokens je Anfrage, die das Labor nie erreicht.
CLAUDE_PRICES = {
    "claude-opus-5-6": ("4.00", "20.00", "0.20"),
    "claude-sonnet-5-6": ("2.00", "10.00", "0.10"),
    "claude-haiku-5-5": ("0.10", "0.50", "0.01"),
    "claude-fable-5-2": ("8.00", "40.00", "0.20"),
}
