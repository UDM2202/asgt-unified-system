"""Login throttling: count failed attempts per email and per IP address in the shared cache.

Locked-out attempts are refused before the password is checked, so guessing gets no feedback.
A successful login clears the counter for that email.
"""

import hashlib

from django.conf import settings
from django.core.cache import cache


def client_ip(request):
    # Behind Caddy the real address is the last one it appended; anything earlier can be forged by the client.
    forwarded = request.META.get("HTTP_X_FORWARDED_FOR", "")
    if forwarded:
        return forwarded.split(",")[-1].strip()
    return request.META.get("REMOTE_ADDR", "")


def _keys(request, email):
    digest = hashlib.sha256((email or "").strip().lower().encode()).hexdigest()[:32]
    return f"login-fail:email:{digest}", f"login-fail:ip:{client_ip(request)}"


def _window():
    return settings.LOGIN_LOCKOUT_MINUTES * 60


def is_locked(request, email):
    email_key, ip_key = _keys(request, email)
    limit = settings.LOGIN_MAX_FAILURES
    return (cache.get(email_key, 0) >= limit) or (cache.get(ip_key, 0) >= limit * 3)


def record_failure(request, email):
    for key in _keys(request, email):
        cache.add(key, 0, _window())
        try:
            cache.incr(key)
        except ValueError:  # expired between add and incr
            cache.set(key, 1, _window())


def clear(request, email):
    cache.delete(_keys(request, email)[0])
