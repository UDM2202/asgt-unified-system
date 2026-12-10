"""Encrypt integration credentials at rest with Fernet (AES-128-CBC + HMAC)."""

import json

from cryptography.fernet import Fernet, InvalidToken
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured


def _fernet():
    key = settings.FIELD_ENCRYPTION_KEY
    if not key:
        raise ImproperlyConfigured("Set FIELD_ENCRYPTION_KEY to store integration credentials.")
    return Fernet(key.encode() if isinstance(key, str) else key)


def encrypt_json(data):
    return _fernet().encrypt(json.dumps(data or {}).encode()).decode()


def decrypt_json(token):
    if not token:
        return {}
    try:
        return json.loads(_fernet().decrypt(token.encode()))
    except InvalidToken as exc:
        raise ImproperlyConfigured(
            "Stored credentials can't be decrypted. FIELD_ENCRYPTION_KEY has changed; re-enter the credentials."
        ) from exc
