from django.contrib import admin

from .models import IntegrationConfig, WebhookDelivery


@admin.register(IntegrationConfig)
class IntegrationConfigAdmin(admin.ModelAdmin):
    list_display = ["provider", "is_active", "updated_at", "updated_by"]
    exclude = ["encrypted_credentials"]  # secrets are edited on the Integrations page only
    readonly_fields = ["updated_by"]


@admin.register(WebhookDelivery)
class WebhookDeliveryAdmin(admin.ModelAdmin):
    list_display = ["received_at", "provider", "event_name", "delivery_id"]
    list_filter = ["provider", "event_name"]
