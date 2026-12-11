from contextvars import ContextVar

from django.dispatch import Signal

from apps.core.bulk import bulk_import

from .models import Event

# Sent after every event is written. The automation engine listens to this.
event_recorded = Signal()

# Set while an automation run executes its actions. Events written meanwhile are tagged with the
# run id, and the engine ignores tagged events, so automations can't trigger each other in a loop.
current_automation_run = ContextVar("current_automation_run", default=None)


def emit(type, *, actor=None, product=None, **payload):
    run_id = current_automation_run.get()
    if run_id:
        payload["via_automation"] = str(run_id)
    if bulk_import.get():
        payload["imported"] = True
    event = Event.objects.create(
        type=type,
        actor=actor if actor and actor.is_authenticated else None,
        product=product,
        payload=payload,
    )
    event_recorded.send(sender=Event, event=event)
    return event
