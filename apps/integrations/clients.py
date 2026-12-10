"""Outbound clients for Slack, WhatsApp Cloud API and email.

Each client raises PermanentError for problems retrying can't fix (not configured, 4xx) and
TransientError for ones it might (timeouts, 5xx, rate limits). The automation runner retries
only TransientError.
"""

import logging

import requests
from django.core.mail import send_mail

from .models import IntegrationConfig, Provider

log = logging.getLogger(__name__)
TIMEOUT = 10


class IntegrationError(Exception):
    pass


class PermanentError(IntegrationError):
    pass


class TransientError(IntegrationError):
    pass


def _raise_for(response, service):
    if response.status_code == 429 or response.status_code >= 500:
        raise TransientError(f"{service} returned {response.status_code}: {response.text[:200]}")
    if response.status_code >= 400:
        raise PermanentError(f"{service} rejected the request ({response.status_code}): {response.text[:300]}")


def _post(url, service, **kwargs):
    try:
        return requests.post(url, timeout=TIMEOUT, **kwargs)
    except (requests.Timeout, requests.ConnectionError) as exc:
        raise TransientError(f"Couldn't reach {service}: {exc}") from exc


# --------------------------------------------------------------------------- Slack


class SlackClient:
    """Uses a bot token (chat.postMessage, any channel) if set, else an incoming webhook URL."""

    def __init__(self, config):
        creds = config.credentials
        self.webhook_url = creds.get("webhook_url", "")
        self.bot_token = creds.get("bot_token", "")
        self.default_channel = config.options.get("default_channel", "")

    def send(self, text, channel=None):
        channel = channel or self.default_channel
        if self.bot_token:
            if not channel:
                raise PermanentError("Pick a Slack channel: the bot token needs one and there's no default.")
            r = _post(
                "https://slack.com/api/chat.postMessage",
                "Slack",
                json={"channel": channel, "text": text},
                headers={"Authorization": f"Bearer {self.bot_token}"},
            )
            _raise_for(r, "Slack")
            body = r.json()
            if not body.get("ok"):
                error = body.get("error", "unknown_error")
                if error in ("ratelimited", "service_unavailable", "internal_error"):
                    raise TransientError(f"Slack error: {error}")
                raise PermanentError(f"Slack error: {error}")
            return {"channel": body.get("channel"), "ts": body.get("ts")}
        if self.webhook_url:
            r = _post(self.webhook_url, "Slack", json={"text": text})
            _raise_for(r, "Slack")
            return {"delivered": True}
        raise PermanentError("Slack has no webhook URL or bot token.")


# --------------------------------------------------------------------------- WhatsApp


class MockWhatsAppClient:
    """Stands in for the Cloud API until real credentials are added. Logs instead of sending."""

    mode = "mock"

    def send_text(self, to, body):
        log.info("WhatsApp (mock) text to %s: %s", to, body)
        return {"mock": True, "to": to, "type": "text", "body": body}

    def send_template(self, to, name, language="en", params=None):
        log.info("WhatsApp (mock) template %s to %s %s", name, to, params)
        return {"mock": True, "to": to, "type": "template", "template": name, "params": params or []}


class CloudWhatsAppClient:
    """Meta WhatsApp Cloud API. Free-form text only works inside the 24 hour customer window;
    outside it, Meta requires an approved template."""

    mode = "live"

    def __init__(self, config):
        creds = config.credentials
        self.token = creds.get("access_token", "")
        self.phone_number_id = config.options.get("phone_number_id", "")
        self.version = config.options.get("api_version") or "v21.0"
        if not (self.token and self.phone_number_id):
            raise PermanentError("WhatsApp needs a phone number ID and an access token.")

    def _send(self, payload):
        r = _post(
            f"https://graph.facebook.com/{self.version}/{self.phone_number_id}/messages",
            "WhatsApp",
            json={"messaging_product": "whatsapp", **payload},
            headers={"Authorization": f"Bearer {self.token}"},
        )
        _raise_for(r, "WhatsApp")
        data = r.json()
        return {"message_id": (data.get("messages") or [{}])[0].get("id"), "to": payload["to"]}

    def send_text(self, to, body):
        return self._send({"to": to, "type": "text", "text": {"body": body[:4096]}})

    def send_template(self, to, name, language="en", params=None):
        template = {"name": name, "language": {"code": language}}
        if params:
            template["components"] = [
                {"type": "body", "parameters": [{"type": "text", "text": str(p)} for p in params]}
            ]
        return self._send({"to": to, "type": "template", "template": template})


def whatsapp_client():
    config = IntegrationConfig.active(Provider.WHATSAPP)
    if config is None:
        raise PermanentError("WhatsApp isn't switched on. Turn it on under Integrations.")
    if config.options.get("mode", "mock") == "mock":
        return MockWhatsAppClient()
    return CloudWhatsAppClient(config)


def slack_client():
    config = IntegrationConfig.active(Provider.SLACK)
    if config is None:
        raise PermanentError("Slack isn't switched on. Turn it on under Integrations.")
    return SlackClient(config)


# --------------------------------------------------------------------------- Email


def send_email_now(to, subject, body):
    """Sends with the SMTP settings from EMAIL_URL. SMTP failures count as transient."""
    recipients = [to] if isinstance(to, str) else list(to)
    if not recipients:
        raise PermanentError("The email has no recipients.")
    try:
        send_mail(subject, body, None, recipients)
    except OSError as exc:
        raise TransientError(f"Couldn't send email: {exc}") from exc
    return {"to": recipients}
