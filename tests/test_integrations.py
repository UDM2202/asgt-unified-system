import hashlib
import hmac
import json

import pytest
from django.urls import reverse

from apps.events.models import Event, EventType
from apps.integrations import clients
from apps.integrations.models import IntegrationConfig, WebhookDelivery

SECRET = "s3cret-webhook-value"


class FakeResponse:
    def __init__(self, status=200, body=None, text=""):
        self.status_code = status
        self._body = body if body is not None else {}
        self.text = text or json.dumps(self._body)

    def json(self):
        return self._body


@pytest.fixture
def github(db, sdh):
    config = IntegrationConfig(provider="github", is_active=True, options={"repositories": {"asgt/sdh-web": "sdh"}})
    config.credentials = {"webhook_secret": SECRET}
    config.save()
    return config


def sign(body, secret=SECRET):
    return "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


def post_hook(client, event, data, delivery="d-1", secret=SECRET, signature=None):
    body = json.dumps(data).encode()
    return client.post(
        reverse("integrations:github_webhook"),
        data=body,
        content_type="application/json",
        HTTP_X_GITHUB_EVENT=event,
        HTTP_X_GITHUB_DELIVERY=delivery,
        HTTP_X_HUB_SIGNATURE_256=signature if signature is not None else sign(body, secret),
    )


ISSUE = {
    "action": "opened",
    "repository": {"full_name": "ASGT/sdh-web"},
    "sender": {"login": "dev1"},
    "issue": {"number": 7, "title": "Beam table overflows", "body": "Steps...", "html_url": "https://github.com/asgt/sdh-web/issues/7",
              "user": {"login": "dev1"}, "labels": [{"name": "bug"}]},
}


def test_credentials_are_encrypted_at_rest(db):
    config = IntegrationConfig(provider="slack")
    config.credentials = {"bot_token": "xoxb-very-secret-token"}
    config.save()
    raw = IntegrationConfig.objects.values_list("encrypted_credentials", flat=True).get()
    assert "xoxb" not in raw
    assert IntegrationConfig.objects.get().credentials["bot_token"] == "xoxb-very-secret-token"
    assert config.secret_hint("bot_token") == "…oken"


def test_github_webhook_rejects_bad_signature(client, github):
    assert post_hook(client, "issues", ISSUE, signature="sha256=deadbeef").status_code == 403
    assert post_hook(client, "issues", ISSUE, secret="wrong").status_code == 403
    assert post_hook(client, "issues", ISSUE, signature="").status_code == 403
    assert not Event.objects.filter(type=EventType.GITHUB_ISSUE_OPENED).exists()


def test_github_webhook_off_returns_404(client, github):
    github.is_active = False
    github.save()
    assert post_hook(client, "issues", ISSUE).status_code == 404


def test_github_issue_opened_creates_event_with_product(client, github, sdh):
    response = post_hook(client, "issues", ISSUE)
    assert response.json() == {"status": "ok", "handled": "issue_opened"}
    event = Event.objects.get(type=EventType.GITHUB_ISSUE_OPENED)
    assert event.product == sdh
    assert event.payload["title"] == "Beam table overflows"
    assert event.payload["repository"] == "asgt/sdh-web"
    assert event.payload["labels"] == ["bug"]
    assert Event.objects.filter(type=EventType.WEBHOOK_RECEIVED).count() == 1


def test_github_redelivery_is_ignored(client, github):
    post_hook(client, "issues", ISSUE, delivery="same")
    assert post_hook(client, "issues", ISSUE, delivery="same").json()["status"] == "duplicate"
    assert Event.objects.filter(type=EventType.GITHUB_ISSUE_OPENED).count() == 1
    assert WebhookDelivery.objects.count() == 1


def test_github_pr_merged_and_unmerged(client, github):
    pr = {
        "action": "closed",
        "repository": {"full_name": "asgt/sdh-web"},
        "pull_request": {"number": 3, "title": "Fix LCE-1 deflection", "merged": True, "html_url": "u", "user": {"login": "dev1"},
                         "head": {"ref": "fix/LCE-1"}, "base": {"ref": "main"}, "body": ""},
    }
    assert post_hook(client, "pull_request", pr, delivery="a").json()["handled"] == "pr_merged"
    pr["pull_request"]["merged"] = False
    assert post_hook(client, "pull_request", pr, delivery="b").json()["handled"] == "pr_closed_unmerged"
    assert Event.objects.filter(type=EventType.GITHUB_PR_MERGED).count() == 1


def test_github_ping(client, github):
    assert post_hook(client, "ping", {"zen": "hi"}).json()["handled"] == "ping"


def test_slack_webhook_and_errors(db, monkeypatch):
    config = IntegrationConfig(provider="slack", is_active=True)
    config.credentials = {"webhook_url": "https://hooks.slack.com/services/x"}
    config.save()
    sent = []
    monkeypatch.setattr(clients.requests, "post", lambda url, **kw: sent.append((url, kw)) or FakeResponse(200, text="ok"))
    clients.slack_client().send("hello")
    assert sent[0][1]["json"] == {"text": "hello"}

    monkeypatch.setattr(clients.requests, "post", lambda url, **kw: FakeResponse(503, text="busy"))
    with pytest.raises(clients.TransientError):
        clients.slack_client().send("hello")
    monkeypatch.setattr(clients.requests, "post", lambda url, **kw: FakeResponse(404, text="no_service"))
    with pytest.raises(clients.PermanentError):
        clients.slack_client().send("hello")


def test_slack_bot_token_error_is_permanent(db, monkeypatch):
    config = IntegrationConfig(provider="slack", is_active=True, options={"default_channel": "#dev"})
    config.credentials = {"bot_token": "xoxb-1"}
    config.save()
    monkeypatch.setattr(clients.requests, "post", lambda url, **kw: FakeResponse(200, {"ok": False, "error": "channel_not_found"}))
    with pytest.raises(clients.PermanentError, match="channel_not_found"):
        clients.slack_client().send("hi")


def test_whatsapp_mock_and_live(db, monkeypatch):
    config = IntegrationConfig(provider="whatsapp", is_active=True, options={"mode": "mock"})
    config.save()
    assert clients.whatsapp_client().send_text("2348000000000", "hi")["mock"] is True

    config.options = {"mode": "live", "phone_number_id": "123"}
    config.credentials = {"access_token": "EAAG-token"}
    config.save()
    calls = []
    monkeypatch.setattr(
        clients.requests, "post",
        lambda url, **kw: calls.append((url, kw)) or FakeResponse(200, {"messages": [{"id": "wamid.1"}]}),
    )
    result = clients.whatsapp_client().send_template("2348000000000", "task_due", "en", ["LCE-1"])
    url, kw = calls[0]
    assert url.endswith("/123/messages")
    assert kw["headers"]["Authorization"] == "Bearer EAAG-token"
    assert kw["json"]["template"]["components"][0]["parameters"] == [{"type": "text", "text": "LCE-1"}]
    assert result["message_id"] == "wamid.1"


def test_whatsapp_off_is_permanent_error(db):
    with pytest.raises(clients.PermanentError):
        clients.whatsapp_client()


def test_integrations_page_admin_only(client_for, manager, admin):
    assert client_for(manager).get(reverse("integrations:index")).status_code == 403
    html = client_for(admin).get(reverse("integrations:index")).content.decode()
    assert "GitHub" in html and "Slack" in html and "WhatsApp" in html


def test_saving_slack_keeps_blank_secrets(client_for, admin, htmx):
    c = client_for(admin)
    c.post(reverse("integrations:save", args=["slack"]),
           {"is_active": "on", "webhook_url": "https://hooks.slack.com/services/abc", "default_channel": "#ops"}, **htmx)
    config = IntegrationConfig.get("slack")
    assert config.is_active and config.options["default_channel"] == "#ops"
    c.post(reverse("integrations:save", args=["slack"]), {"is_active": "on", "webhook_url": "", "default_channel": "#dev"}, **htmx)
    config.refresh_from_db()
    assert config.credentials["webhook_url"] == "https://hooks.slack.com/services/abc"
    html = c.get(reverse("integrations:index")).content.decode()
    assert "hooks.slack.com/services/abc" not in html  # never echoed back


def test_slack_form_validates_url(client_for, admin, htmx):
    response = client_for(admin).post(reverse("integrations:save", args=["slack"]), {"webhook_url": "https://evil.example"}, **htmx)
    assert "hooks.slack.com" in response.content.decode()
    assert IntegrationConfig.get("slack") is None


def test_github_form_parses_repository_mapping(client_for, admin, htmx):
    c = client_for(admin)
    c.post(reverse("integrations:save", args=["github"]),
           {"is_active": "on", "webhook_secret": "abc123abc123", "repositories": "ASGT/sdh-web = sdh\n\nasgt/prepj = prep-j"}, **htmx)
    assert IntegrationConfig.get("github").options["repositories"] == {"asgt/sdh-web": "sdh", "asgt/prepj": "prep-j"}
    response = c.post(reverse("integrations:save", args=["github"]), {"repositories": "asgt/x = nope"}, **htmx)
    assert "isn&#x27;t a product" in response.content.decode()
