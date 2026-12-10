from django.dispatch import Signal

from .models import Event

# Sent after every event is written. Phase 2's automation engine listens to this.
event_recorded = Signal()


def emit(type, *, actor=None, product=None, **payload):
    event = Event.objects.create(
        type=type,
        actor=actor if actor and actor.is_authenticated else None,
        product=product,
        payload=payload,
    )
    event_recorded.send(sender=Event, event=event)
    return event
