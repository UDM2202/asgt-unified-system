from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.http import Http404
from django.shortcuts import render
from django.urls import reverse
from django.views.decorators.http import require_POST

from apps.accounts.permissions import admin_required
from apps.core import audit
from apps.core.http import toast_response, with_toast

from .clients import IntegrationError, MockWhatsAppClient, send_email_now, slack_client, whatsapp_client
from .forms import FORMS
from .models import IntegrationConfig, Provider, WebhookDelivery

DESCRIPTIONS = {
    "github": "Turn new issues and merged pull requests into automation triggers.",
    "slack": "Let automations post messages to your Slack channels.",
    "whatsapp": "Let automations send WhatsApp text and template messages.",
}


def _card(request, provider, form=None):
    config = IntegrationConfig.get(provider)
    ctx = {
        "provider": provider,
        "provider_label": Provider(provider).label,
        "description": DESCRIPTIONS[provider],
        "config": config,
        "form": form or FORMS[provider](config=config),
    }
    if provider == "github":
        ctx["webhook_url"] = settings.SITE_URL + reverse("integrations:github_webhook")
        ctx["deliveries"] = WebhookDelivery.objects.filter(provider="github").order_by("-received_at")[:5]
    if provider == "whatsapp":
        ctx["mock"] = not config or config.options.get("mode", "mock") == "mock"
    return ctx


@login_required
@admin_required
def index(request):
    cards = [_card(request, p) for p in FORMS]
    email = {"backend": settings.EMAIL_BACKEND.rsplit(".", 2)[-2], "host": getattr(settings, "EMAIL_HOST", "")}
    return render(request, "integrations/index.html", {"cards": cards, "email": email, "nav_section": "integrations"})


@login_required
@admin_required
@require_POST
def save(request, provider):
    if provider not in FORMS:
        raise Http404
    config = IntegrationConfig.get(provider)
    form = FORMS[provider](request.POST, config=config)
    if not form.is_valid():
        return render(request, "integrations/_card.html", _card(request, provider, form))
    before = {"is_active": config.is_active, "options": config.options} if config else None
    config = form.save(provider, request.user)
    # Audit what changed, but never the secrets themselves.
    audit.record(request.user, "update" if before else "create", config, before, {"is_active": config.is_active, "options": config.options})
    return with_toast(render(request, "integrations/_card.html", _card(request, provider)), f"{Provider(provider).label} settings saved")


@login_required
@admin_required
@require_POST
def test(request, provider):
    try:
        if provider == "slack":
            slack_client().send("ASGT Hub test message. Slack is connected.")
            message = "Test message sent to Slack"
        elif provider == "whatsapp":
            to = (request.POST.get("to") or "").strip().lstrip("+")
            if not to.isdigit():
                return toast_response("Enter a number in international format to send the test to.", status=422, tone="error")
            client = whatsapp_client()
            client.send_template(to, "hello_world", "en_US")
            message = "Logged a test message (test mode)" if isinstance(client, MockWhatsAppClient) else "Test message sent on WhatsApp"
        elif provider == "email":
            send_email_now(request.user.email, "ASGT Hub test email", "Email from ASGT Hub is working.")
            message = f"Test email sent to {request.user.email}"
        else:
            raise Http404
    except IntegrationError as exc:
        return toast_response(str(exc), status=422, tone="error")
    return toast_response(message)
