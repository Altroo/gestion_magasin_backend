"""
Test-specific settings. Inherits from the main settings module and overrides
only what is necessary for the test environment.
"""

from gestion_magasin_backend.settings import *  # noqa: F401, F403

# -- Overrides ---------------------------------------------------------------

DEBUG = True

ALLOWED_HOSTS = ["127.0.0.1", "localhost"]
USE_I18N = False

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": BASE_DIR / "test.sqlite3",  # noqa: F405
    }
}

# Disable simple_history in tests for speed
INSTALLED_APPS = [
    app for app in INSTALLED_APPS if app != "simple_history"  # noqa: F405
]
MIDDLEWARE = [
    mw
    for mw in MIDDLEWARE
    if mw != "simple_history.middleware.HistoryRequestMiddleware"  # noqa: F405
]

# Use in-memory email backend
MAILERS = {
    "default": {
        "BACKEND": "django.core.mail.backends.locmem.EmailBackend",
    },
}

# Celery eager mode so tasks run synchronously in tests
CELERY_TASK_ALWAYS_EAGER = True
CELERY_TASK_EAGER_PROPAGATES = True

# Disable throttling in tests to avoid rate-limit flakiness
REST_FRAMEWORK["DEFAULT_THROTTLE_CLASSES"] = []  # noqa: F405
REST_FRAMEWORK["DEFAULT_THROTTLE_RATES"] = {  # noqa: F405
    "anon": "10000/minute",
    "user": "10000/minute",
    "login": "10000/minute",
    "password_reset": "10000/minute",
}

# Use a test-only secret key with sufficient length for JWT signing.
SECRET_KEY = "gestion_magasin-test-secret-key-2026-abcdef-123456"

# Use in-memory channel layer (no Redis dependency for tests)
CHANNEL_LAYERS = {
    "default": {
        "BACKEND": "channels.layers.InMemoryChannelLayer",
    },
}

CACHES = {
    **CACHES,  # noqa: F405
    "checkout": {
        "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
        "LOCATION": "checkout-tests",
    },
}

# Static CORS for tests and local Playwright checks.
CORS_ALLOWED_ORIGINS = (
    "http://localhost:3006",
    "http://127.0.0.1:3006",
)
CORS_ORIGIN_WHITELIST = CORS_ALLOWED_ORIGINS

ACCOUNT_DEFAULT_HTTP_PROTOCOL = "http"
SECURE_SSL_REDIRECT = False
