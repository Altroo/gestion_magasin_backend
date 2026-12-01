"""Django settings for the gestion_magasin project."""

import os
from datetime import timedelta
from pathlib import Path

from decouple import config

BASE_DIR = Path(__file__).resolve().parent.parent

SECRET_KEY = config("SECRET_KEY")

DEBUG = config("DEBUG", cast=bool, default=False)

ALLOWED_HOSTS = config("ALLOWED_HOSTS", default="127.0.0.1,localhost").split(",")

CSRF_TRUSTED_ORIGINS = config(
    "CSRF_TRUSTED_ORIGINS", default="http://127.0.0.1,http://localhost"
).split(",")

SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")

INSTALLED_APPS = [
    "chat_ai.apps.ChatAIConfig",
    "ai_assistant.apps.AiAssistantConfig",
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "daphne",
    "django.contrib.staticfiles",
    "django.contrib.sites",
    "django.contrib.postgres",
    "corsheaders",
    "channels",
    "ws.apps.WsConfig",
    "rest_framework",
    "rest_framework_simplejwt",
    "dj_rest_auth",
    "simple_history",
    "account.apps.AccountConfig",
    "store.apps.StoreConfig",
    "catalog.apps.CatalogConfig",
    "stock.apps.StockConfig",
    "sales.apps.SalesConfig",
    "attendance.apps.AttendanceConfig",
    "finance.apps.FinanceConfig",
    "notification.apps.NotificationConfig",
    "axes",
]

MIDDLEWARE = [
    "corsheaders.middleware.CorsMiddleware",
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.locale.LocaleMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "account.middleware.PointageOnlyAccessMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "simple_history.middleware.HistoryRequestMiddleware",
    "axes.middleware.AxesMiddleware",
]

STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {
        "BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage"
    },
}

ROOT_URLCONF = "gestion_magasin_backend.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [os.path.join(BASE_DIR, "templates")],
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

CORS_ALLOWED_ORIGINS = config(
    "CORS_ALLOWED_ORIGINS", default="http://localhost:3006"
).split(",")
CORS_ALLOW_CREDENTIALS = True

ASGI_APPLICATION = "gestion_magasin_backend.asgi.application"
WSGI_APPLICATION = "gestion_magasin_backend.wsgi.application"

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.postgresql_psycopg2",
        "NAME": config("POSTGRES_DB", "postgres"),
        "USER": config("POSTGRES_USER", "postgres"),
        "PASSWORD": config("POSTGRES_PASSWORD", ""),
        "HOST": config("POSTGRES_HOST", "db"),
        "PORT": config("POSTGRES_PORT", "5432"),
        # With ASGI (Daphne) each request runs in its own thread;
        # persistent connections (CONN_MAX_AGE > 0) pile up and
        # quickly exhaust PostgreSQL's max_connections limit.
        # Use 0 so each request closes its connection when done.
        "CONN_MAX_AGE": 0,
        "CONN_HEALTH_CHECKS": True,
    },
}

AUTH_PASSWORD_VALIDATORS = [
    {
        "NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator",
    },
    {
        "NAME": "django.contrib.auth.password_validation.MinimumLengthValidator",
    },
    {
        "NAME": "django.contrib.auth.password_validation.CommonPasswordValidator",
    },
    {
        "NAME": "django.contrib.auth.password_validation.NumericPasswordValidator",
    },
]

LANGUAGE_CODE = config("LANGUAGE_CODE", default="fr")
LANGUAGES = [
    ("fr", "Français"),
    ("en", "English"),
]

LOCALE_PATHS = [
    BASE_DIR / "locale",
]

TIME_ZONE = "Africa/Casablanca"

USE_I18N = config("USE_I18N", cast=bool, default=True)

USE_TZ = True

STATIC_URL = "/static/"
STATIC_PATH = "static"
# Generate assets separately so a host mount cannot replace current Django CSS.
STATIC_ROOT = BASE_DIR / "staticfiles"
STATICFILES_DIRS = ()
MEDIA_ROOT = os.path.join(BASE_DIR, "media")
MEDIA_URL = "/media/"

DATA_UPLOAD_MAX_MEMORY_SIZE = 20971520  # 20MB
FILE_UPLOAD_MAX_MEMORY_SIZE = 20971520  # 20MB
MAX_BASE64_IMAGE_SIZE = 15 * 1024 * 1024  # 15MB base64

AUTH_USER_MODEL = "accounts.CustomUser"
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

AUTHENTICATION_BACKENDS = [
    "axes.backends.AxesStandaloneBackend",
    "django.contrib.auth.backends.ModelBackend",
]
SITE_ID = 1

REST_FRAMEWORK = dict(
    DEFAULT_AUTHENTICATION_CLASSES=("account.register.RegisterJWTAuthentication",),
    DEFAULT_FILTER_BACKENDS=["django_filters.rest_framework.DjangoFilterBackend"],
    DEFAULT_PERMISSION_CLASSES=("rest_framework.permissions.IsAuthenticated",),
    DEFAULT_PAGINATION_CLASS="rest_framework.pagination.PageNumberPagination",
    PAGE_SIZE=20,
    DEFAULT_RENDERER_CLASSES=("rest_framework.renderers.JSONRenderer",),
    EXCEPTION_HANDLER="gestion_magasin_backend.utils.api_exception_handler",
    URL_FORMAT_OVERRIDE=None,
    NON_FIELD_ERRORS_KEY="error",
    TOKEN_MODEL=None,
    DEFAULT_THROTTLE_CLASSES=[
        "rest_framework.throttling.AnonRateThrottle",
        "rest_framework.throttling.UserRateThrottle",
    ],
    DEFAULT_THROTTLE_RATES={
        "anon": "60/minute",
        "user": "200/minute",
        "login": "5/minute",
        "password_reset": "3/minute",
    },
)

REST_AUTH = {
    "USE_JWT": True,
    "JWT_AUTH_RETURN_EXPIRATION": True,
    "JWT_AUTH_COOKIE": "gestion_magasin-jwt-access",
    "JWT_AUTH_REFRESH_COOKIE": "gestion_magasin-jwt-refresh",
    "TOKEN_MODEL": None,
    "OLD_PASSWORD_FIELD_ENABLED": True,
    "JWT_AUTH_HTTPONLY": True,
    "LOGOUT_ON_PASSWORD_CHANGE": True,
}

SIMPLE_JWT = {
    "ACCESS_TOKEN_LIFETIME": timedelta(minutes=15),
    "REFRESH_TOKEN_LIFETIME": timedelta(days=7),
    "BLACKLIST_AFTER_ROTATION": True,
    "ROTATE_REFRESH_TOKENS": True,
}

REDIS_HOST = config("REDIS_HOST")
REDIS_PORT = config("REDIS_PORT")

CACHES = {
    "default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"},
    "checkout": {
        "BACKEND": "django.core.cache.backends.redis.RedisCache",
        "LOCATION": f"redis://{REDIS_HOST}:{REDIS_PORT}/2",
        "KEY_PREFIX": "gestion-magasin-checkout",
        "OPTIONS": {"socket_timeout": 2, "socket_connect_timeout": 2},
    },
}

CHANNEL_LAYERS = {
    "default": {
        "BACKEND": "channels_redis.core.RedisChannelLayer",
        "CONFIG": {
            "hosts": [{"host": REDIS_HOST, "port": int(REDIS_PORT), "socket_timeout": 10, "socket_connect_timeout": 5}],
        },
    },
}

# Celery uses Redis DB 1 (facturation uses DB 0)
CELERY_BROKER_URL = f"redis://{REDIS_HOST}:{REDIS_PORT}/1"
CELERY_RESULT_BACKEND = f"redis://{REDIS_HOST}:{REDIS_PORT}/1"

ACCOUNT_USER_MODEL_USERNAME_FIELD = None
ACCOUNT_USERNAME_REQUIRED = False
ACCOUNT_AUTHENTICATION_METHOD = "email"
ACCOUNT_EMAIL_REQUIRED = True
ACCOUNT_EMAIL_VERIFICATION = "none"
ACCOUNT_MAX_EMAIL_ADDRESSES = 1
ACCOUNT_DEFAULT_HTTP_PROTOCOL = config("ACCOUNT_DEFAULT_HTTP_PROTOCOL", default="https")

EBH_SSO_APP_SLUG = config("EBH_SSO_APP_SLUG", default="gestion_magasin")
EBH_SSO_VERIFY_URL = config(
    "EBH_SSO_VERIFY_URL",
    default="http://localhost:8004/api/account/sso/verify/",
)
EBH_SSO_SHARED_SECRET = config(
    "EBH_SSO_SHARED_SECRET",
    default="development-ebh-sso-secret" if DEBUG else "",
)

MAILERS = {
    "default": {
        "BACKEND": config(
            "EMAIL_BACKEND", default="django.core.mail.backends.console.EmailBackend"
        ),
    },
}
# Keep existing environment variables; only SMTP accepts these options.
if MAILERS["default"]["BACKEND"] == "django.core.mail.backends.smtp.EmailBackend":
    MAILERS["default"]["OPTIONS"] = {
        "host": config("EMAIL_HOST", default="smtp.gmail.com"),
        "use_tls": config("EMAIL_USE_TLS", default=True, cast=bool),
        "port": config("EMAIL_PORT", default=587, cast=int),
        "username": config("EMAIL_HOST_USER", default=""),
        "password": config("EMAIL_HOST_PASSWORD", default=""),
        "timeout": config("EMAIL_TIMEOUT", default=30, cast=int),
    }
DEFAULT_FROM_EMAIL = config("DEFAULT_FROM_EMAIL", default="")
SERVER_EMAIL = config("SERVER_EMAIL", default="")

API_URL = config("API_URL")
FRONTEND_URL = config("FRONTEND_URL", default="")

# ──────────────────────────────────────────────
# Security settings
# ──────────────────────────────────────────────

# Cookie security
SESSION_COOKIE_SECURE = not DEBUG
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
CSRF_COOKIE_SECURE = not DEBUG
CSRF_COOKIE_HTTPONLY = True
CSRF_COOKIE_SAMESITE = "Lax"

# HTTPS enforcement (handled by nginx in production, but belt-and-suspenders)
SECURE_SSL_REDIRECT = config("SECURE_SSL_REDIRECT", default=not DEBUG, cast=bool)
SECURE_HSTS_SECONDS = 31536000
SECURE_HSTS_INCLUDE_SUBDOMAINS = True
SECURE_HSTS_PRELOAD = True
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_BROWSER_XSS_FILTER = True

# ──────────────────────────────────────────────
# Django Axes — brute-force protection
# ──────────────────────────────────────────────
AXES_FAILURE_LIMIT = 5  # Lock after 5 failed attempts
AXES_COOLOFF_TIME = timedelta(minutes=15)  # Lockout duration
AXES_RESET_ON_SUCCESS = True  # Reset counter on successful login
AXES_LOCKOUT_CALLABLE = None  # Use default 403 response
# Get real IP from X-Forwarded-For header (behind nginx proxy)
AXES_IPWARE_PROXY_COUNT = 1
AXES_IPWARE_PROXY_ORDER = "left-most"

AI_ASSISTANT_ENABLED = config("AI_ASSISTANT_ENABLED", default=False, cast=bool)
AI_ASSISTANT_SERVICE_NAME = config(
    "AI_ASSISTANT_SERVICE_NAME", default="gestion_magasin"
)
AI_ASSISTANT_SERVICE_SECRET = config("AI_ASSISTANT_SERVICE_SECRET", default="")
AI_ASSISTANT_GATEWAY_URL = config(
    "AI_ASSISTANT_GATEWAY_URL", default="http://ai-assistant-gateway:8080"
)
AI_ASSISTANT_TIMEOUT_SECONDS = config(
    "AI_ASSISTANT_TIMEOUT_SECONDS", default=185, cast=int
)
AI_PDF_TRANSLATION_ENABLED = config(
    "AI_PDF_TRANSLATION_ENABLED", default=AI_ASSISTANT_ENABLED, cast=bool
)

# Central assistant: activation requires an accepted shared model.
CHAT_AI_ASSISTANT_ENABLED = config("CHAT_AI_ASSISTANT_ENABLED", default=False, cast=bool)
CHAT_AI_MODEL_URL = config("CHAT_AI_MODEL_URL", default="http://chat-ai-model:18090/v1")
CHAT_AI_MODEL_ID = config("CHAT_AI_MODEL_ID", default="")
CHAT_AI_MODEL_KEY = config("CHAT_AI_MODEL_KEY", default="")
CHAT_AI_MODEL_TIMEOUT = config("CHAT_AI_MODEL_TIMEOUT", default=120, cast=int)
CHAT_AI_MODEL_MAX_TOKENS = config("CHAT_AI_MODEL_MAX_TOKENS", default=512, cast=int)
CHAT_AI_RETENTION_DAYS = config("CHAT_AI_RETENTION_DAYS", default=30, cast=int)
CHAT_AI_KNOWLEDGE_PATH = BASE_DIR / "chat_ai" / "knowledge"
