import tempfile

from .base import *  # noqa: F401,F403

DEBUG = False
PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]
EMAIL_BACKEND = "django.core.mail.backends.locmem.EmailBackend"
CELERY_TASK_ALWAYS_EAGER = True
CELERY_TASK_EAGER_PROPAGATES = True
MEDIA_ROOT = tempfile.mkdtemp(prefix="asgt-test-media-")
SITE_URL = "http://testserver"
FIELD_ENCRYPTION_KEY = "Qn3aJ2cJ2wQ8mYb0m8q6vYy1oQzv9m3mX5u8C1n2b3E="
CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}
ADMINS = [("ops@example.com", "ops@example.com")]
