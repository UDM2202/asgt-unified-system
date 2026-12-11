import os

from celery import Celery
from celery.signals import task_failure

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "asgt_hub.settings.dev")

app = Celery("asgt_hub")
app.config_from_object("django.conf:settings", namespace="CELERY")
app.autodiscover_tasks()


@task_failure.connect
def email_admins_on_failure(sender=None, task_id=None, exception=None, args=None, **kwargs):
    """A job failed for good (after its retries). Tell the people in ERROR_EMAILS."""
    from django.core.mail import mail_admins

    name = getattr(sender, "name", "unknown task")
    try:
        mail_admins(
            f"Background job failed: {name}",
            f"Task: {name}\nID: {task_id}\nError: {exception!r}\n\nThe worker log has the full traceback:\n"
            "docker compose -f docker-compose.prod.yml logs worker",
            fail_silently=True,
        )
    except Exception:  # never let alerting take the worker down
        pass
