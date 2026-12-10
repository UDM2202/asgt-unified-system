"""Response helpers for htmx requests."""

import json

from django.contrib import messages
from django.http import HttpResponse


def modal_done(request, message):
    """A modal form succeeded: reload the page underneath and show a toast there."""
    messages.success(request, message)
    response = HttpResponse(status=204)
    response["HX-Refresh"] = "true"
    return response


def with_toast(response, message, tone=None, **extra_events):
    events = {"toast": {"message": message, "tone": tone} if tone else message, **extra_events}
    response["HX-Trigger"] = json.dumps(events)
    return response


def toast_response(message, status=204, tone=None):
    return with_toast(HttpResponse(status=status), message, tone)
