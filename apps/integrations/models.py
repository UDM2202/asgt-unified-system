from django.conf import settings
from django.db import models

from apps.core.models import UUIDModel

from .crypto import decrypt_json, encrypt_json


class Provider(models.TextChoices):
    GITHUB = "github", "GitHub"
    SLACK = "slack", "Slack"
    WHATSAPP = "whatsapp", "WhatsApp"
    EMAIL = "email", "Email"


class IntegrationConfig(UUIDModel):
    """One row per provider. Secrets live encrypted in `encrypted_credentials`; plain settings in `options`."""

    provider = models.CharField(max_length=20, choices=Provider.choices, unique=True)
    is_active = models.BooleanField(default=False)
    options = models.JSONField(default=dict, blank=True, help_text="Non-secret settings.")
    encrypted_credentials = models.TextField(blank=True, editable=False)
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )

    class Meta:
        ordering = ["provider"]

    def __str__(self):
        return self.get_provider_display()

    @property
    def credentials(self):
        return decrypt_json(self.encrypted_credentials)

    @credentials.setter
    def credentials(self, value):
        self.encrypted_credentials = encrypt_json(value)

    def secret_hint(self, name):
        """Last four characters of a stored secret, for display. Never the whole value."""
        value = self.credentials.get(name) or ""
        return f"…{value[-4:]}" if len(value) >= 8 else ("set" if value else "")

    @classmethod
    def get(cls, provider):
        return cls.objects.filter(provider=provider).first()

    @classmethod
    def active(cls, provider):
        return cls.objects.filter(provider=provider, is_active=True).first()


class WebhookDelivery(models.Model):
    """Delivery IDs we've already processed, so a redelivered webhook isn't handled twice."""

    provider = models.CharField(max_length=20, choices=Provider.choices)
    delivery_id = models.CharField(max_length=100)
    event_name = models.CharField(max_length=60, blank=True)
    received_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["provider", "delivery_id"], name="unique_delivery")]
        indexes = [models.Index(fields=["-received_at"])]
