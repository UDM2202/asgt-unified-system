import os

from celery import Celery

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "asgt_hub.settings.dev")

app = Celery("asgt_hub")
app.config_from_object("django.conf:settings", namespace="CELERY")
app.autodiscover_tasks()
