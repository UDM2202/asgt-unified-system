import time
from pathlib import Path

from celery import shared_task
from django.conf import settings
from django.core.mail import mail_admins, send_mail


@shared_task(autoretry_for=(Exception,), retry_backoff=True, max_retries=5)
def send_email(subject, body, recipients):
    send_mail(subject, body, None, recipients)


@shared_task
def check_backups(max_age_hours=36):
    """Email ERROR_EMAILS if the newest database backup is missing or older than max_age_hours."""
    if not settings.BACKUP_DIR:
        return "skipped"
    dumps = sorted(Path(settings.BACKUP_DIR).glob("db-*.dump"), key=lambda p: p.stat().st_mtime)
    age_hours = (time.time() - dumps[-1].stat().st_mtime) / 3600 if dumps else None
    if age_hours is not None and age_hours <= max_age_hours:
        return f"ok: {dumps[-1].name}"
    detail = f"The newest is {dumps[-1].name}, {age_hours:.0f} hours old." if dumps else "There are no backups at all."
    mail_admins(
        "Backups have stopped",
        f"No database backup in the last {max_age_hours} hours. {detail}\n\n"
        "Check the backup service:\ndocker compose -f docker-compose.prod.yml logs backup",
    )
    return "stale"
