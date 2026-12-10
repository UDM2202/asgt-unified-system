from celery import shared_task
from django.core.mail import send_mail


@shared_task(autoretry_for=(Exception,), retry_backoff=True, max_retries=5)
def send_email(subject, body, recipients):
    send_mail(subject, body, None, recipients)
