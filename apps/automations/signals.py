from django.db import transaction
from django.dispatch import receiver

from apps.events.services import event_recorded

from .models import Trigger

TRIGGER_TYPES = set(Trigger.values)


@receiver(event_recorded)
def queue_automations(sender, event, **kwargs):
    if event.type in TRIGGER_TYPES and not event.payload.get("via_automation") and not event.payload.get("imported"):
        from .tasks import dispatch_event

        transaction.on_commit(lambda: dispatch_event.delay(str(event.pk)))
