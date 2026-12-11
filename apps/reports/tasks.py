import datetime

from celery import shared_task
from django.conf import settings
from django.template.loader import render_to_string
from django.utils import timezone

from apps.accounts.models import User
from apps.core.tasks import send_email

from . import metrics


def weekly_email(user, week_start):
    """Subject and plain-text body of one person's weekly report, scoped to the products they can see."""
    report = metrics.weekly(user, week_start)
    start, end = report["week_start"], report["week_end"]
    subject = f"ASGT Hub weekly report: {start.day} {start:%b} to {end.day} {end:%b}"
    body = render_to_string(
        "emails/weekly_report.txt",
        {"user": user, "r": report, "site_url": settings.SITE_URL},
    )
    return subject, body


@shared_task
def send_weekly_reports():
    """Monday morning: last week's report to everyone who opted in under Account settings."""
    last_week = timezone.localdate() - datetime.timedelta(days=7)
    sent = 0
    for user in User.objects.filter(is_active=True, weekly_report=True):
        subject, body = weekly_email(user, last_week)
        send_email.delay(subject, body, [user.email])
        sent += 1
    return sent
