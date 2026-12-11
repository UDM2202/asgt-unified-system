"""Create in-app notifications and send the matching email in the background."""

from django.conf import settings
from django.db import transaction

from .bulk import bulk_import
from .models import Notification
from .tasks import send_email


def notify(recipient, *, kind, text, url="", actor=None, email_subject=None, email_body=None):
    if actor is not None and recipient.pk == actor.pk:
        return None  # never notify people about their own actions
    if not recipient.is_active or bulk_import.get():
        return None
    note = Notification.objects.create(recipient=recipient, actor=actor, kind=kind, text=text[:255], url=url)
    if email_subject:
        body = email_body or f"{text}\n\n{settings.SITE_URL}{url}\n"
        transaction.on_commit(lambda: send_email.delay(email_subject, body, [recipient.email]))
    return note
