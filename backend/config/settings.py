"""
Django settings for the CodeXplain backend.

Anything that differs between local development and Render comes from
environment variables (see .env.example). The defaults here are for local work.
"""

import os
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

BASE_DIR = Path(__file__).resolve().parent.parent

# ─── Core ─────────────────────────────────────────────────────────────────────
# The fallback secret key is for local development only. Render must set
# DJANGO_SECRET_KEY, and DEBUG=False.
SECRET_KEY = os.environ.get("DJANGO_SECRET_KEY", "dev-secret-key-change-in-production")
DEBUG = os.environ.get("DEBUG", "True") == "True"
ALLOWED_HOSTS = os.environ.get("ALLOWED_HOSTS", "localhost,127.0.0.1").split(",")

# ─── Apps ─────────────────────────────────────────────────────────────────────
INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    # Third-party
    "rest_framework",
    "rest_framework.authtoken",  # the Token model behind register/login
    "corsheaders",
    "drf_spectacular",  # generates the Swagger/OpenAPI docs
    # Ours
    "explainer",
]

# CorsMiddleware goes first so it can answer the browser's preflight (OPTIONS)
# requests before anything else gets a chance to reject them.
MIDDLEWARE = [
    "corsheaders.middleware.CorsMiddleware",
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.debug",
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"

# ─── Database ─────────────────────────────────────────────────────────────────
# PostgreSQL rather than SQLite because the web process and the Celery worker
# both write to it, and SQLite's file locking handles that badly.
DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": os.environ.get("DB_NAME", "codexplain"),
        "USER": os.environ.get("DB_USER", "postgres"),
        "PASSWORD": os.environ.get("DB_PASSWORD", ""),
        "HOST": os.environ.get("DB_HOST", "localhost"),
        "PORT": os.environ.get("DB_PORT", "5432"),
        # Give up after 10 seconds instead of hanging if the database can't be
        # reached. Without this, a bad host can leave a deploy stuck and silent
        # until Render times it out.
        "OPTIONS": {"connect_timeout": 10},
    }
}

# ─── Redis ────────────────────────────────────────────────────────────────────
# One Redis instance is used for both the cache and the Celery broker.
# KEY_PREFIX keeps our cached explanations apart from Celery's own keys.
# IGNORE_EXCEPTIONS turns a Redis outage into cache misses instead of errors.
REDIS_URL = os.environ.get("REDIS_URL", "redis://127.0.0.1:6379/0")

CACHES = {
    "default": {
        "BACKEND": "django_redis.cache.RedisCache",
        "LOCATION": REDIS_URL,
        "OPTIONS": {
            "CLIENT_CLASS": "django_redis.client.DefaultClient",
            "SOCKET_CONNECT_TIMEOUT": 5,
            "SOCKET_TIMEOUT": 5,
            "IGNORE_EXCEPTIONS": True,
        },
        "KEY_PREFIX": "codexplain",
        "TIMEOUT": 60 * 60 * 24,  # cached explanations live for 24 hours
    }
}

# ─── Celery ───────────────────────────────────────────────────────────────────
# A Groq call can take several seconds, so the view hands it to a worker and
# returns straight away. The frontend then polls for the result.
# config/celery.py loads these with config_from_object(namespace="CELERY").
CELERY_BROKER_URL = REDIS_URL
CELERY_RESULT_BACKEND = REDIS_URL
CELERY_ACCEPT_CONTENT = ["json"]
CELERY_TASK_SERIALIZER = "json"
CELERY_RESULT_SERIALIZER = "json"
CELERY_TIMEZONE = "UTC"
CELERY_TASK_TRACK_STARTED = True
CELERY_TASK_TIME_LIMIT = 60  # stop any single task that runs past a minute

# ─── Django REST Framework ────────────────────────────────────────────────────
# There are no default throttle classes on purpose. Only the explain endpoint
# is throttled (set on the view itself), because it's the only one that costs
# money. Polling and the health check stay free, otherwise one explanation
# would use up most of the hourly limit.
# Register and login use their own "auth" scope so brute-force attempts don't
# eat into the explain limit.
# Rates come from the environment so they can be loosened locally (for example
# THROTTLE_ANON=1000/hour in backend/.env) without editing code.
REST_FRAMEWORK = {
    "DEFAULT_THROTTLE_RATES": {
        "anon": os.environ.get("THROTTLE_ANON", "10/hour"),
        "user": os.environ.get("THROTTLE_USER", "100/hour"),
        "auth": os.environ.get("THROTTLE_AUTH", "20/hour"),
    },
    # Every error goes through one handler so the frontend always gets the
    # same shape: error, code, status_code.
    "EXCEPTION_HANDLER": "core.exceptions.custom_exception_handler",
    "DEFAULT_SCHEMA_CLASS": "drf_spectacular.openapi.AutoSchema",
    "DEFAULT_RENDERER_CLASSES": [
        "rest_framework.renderers.JSONRenderer",
    ],
    "DEFAULT_PARSER_CLASSES": [
        "rest_framework.parsers.JSONParser",
    ],
    "DEFAULT_AUTHENTICATION_CLASSES": [
        "rest_framework.authentication.TokenAuthentication",
        "rest_framework.authentication.SessionAuthentication",
    ],
}

# Swagger UI is at /api/schema/swagger-ui/, ReDoc at /api/schema/redoc/.
SPECTACULAR_SETTINGS = {
    "TITLE": "CodeXplain API",
    "DESCRIPTION": "AI-powered code explanation service with Redis caching and async processing.",
    "VERSION": "1.0.0",
    "SERVE_INCLUDE_SCHEMA": False,
    "COMPONENT_SPLIT_REQUEST": True,
}

# ─── CORS ─────────────────────────────────────────────────────────────────────
# Comma-separated list of frontend origins, with no trailing slashes.
CORS_ALLOWED_ORIGINS = os.environ.get(
    "CORS_ALLOWED_ORIGINS",
    "http://localhost:5173,http://127.0.0.1:5173",
).split(",")
CORS_ALLOW_CREDENTIALS = True

# ─── Groq ─────────────────────────────────────────────────────────────────────
# The free tier caps output tokens per minute, so keep GROQ_MAX_TOKENS modest.
GROQ_API_KEY = os.environ.get("GROQ_API_KEY", "")
GROQ_MODEL = os.environ.get("GROQ_MODEL", "openai/gpt-oss-20b")
GROQ_MAX_TOKENS = int(os.environ.get("GROQ_MAX_TOKENS", "500"))

# ─── Logging ──────────────────────────────────────────────────────────────────
# This is plain stdlib logging for Django and DRF. structlog (used in the views,
# tasks and the exception handler) isn't configured here. It prints its own
# key=value lines, which is why searching the Render logs for api_exception
# or task_failed works.
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "handlers": {
        "console": {
            "class": "logging.StreamHandler",
        },
    },
    "root": {
        "handlers": ["console"],
        "level": "INFO",
    },
    "loggers": {
        "explainer": {
            "handlers": ["console"],
            "level": "DEBUG" if DEBUG else "INFO",
            "propagate": False,
        },
    },
}

# ─── Static files ─────────────────────────────────────────────────────────────
STATIC_URL = "/static/"
STATIC_ROOT = BASE_DIR / "staticfiles"

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"