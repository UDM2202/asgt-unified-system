"""GitHub webhook receiver.

Security: every request must carry a valid X-Hub-Signature-256 (HMAC-SHA256 of the raw body with
the shared secret). Deliveries are de-duplicated by X-GitHub-Delivery so replays do nothing.
"""

import hashlib
import hmac
import json
import logging

from django.db import IntegrityError, transaction
from django.http import HttpResponseBadRequest, HttpResponseForbidden, HttpResponseNotFound, JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from apps.events.models import EventType
from apps.events.services import emit
from apps.products.models import Product

from .models import IntegrationConfig, Provider, WebhookDelivery

log = logging.getLogger(__name__)
MAX_BODY = 5000  # characters of issue/PR body kept in the event


def valid_signature(secret, body, header):
    if not secret or not header or not header.startswith("sha256="):
        return False
    expected = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, header)


def _product_for(config, repository):
    slug = (config.options.get("repositories") or {}).get((repository or "").lower())
    return Product.objects.filter(slug=slug).first() if slug else None


def _common(data):
    repo = (data.get("repository") or {}).get("full_name", "")
    return {"repository": repo.lower(), "sender": (data.get("sender") or {}).get("login", "")}


@csrf_exempt
@require_POST
def webhook(request):
    config = IntegrationConfig.active(Provider.GITHUB)
    if config is None:
        return HttpResponseNotFound("GitHub integration is off.")
    body = request.body
    if not valid_signature(config.credentials.get("webhook_secret", ""), body, request.headers.get("X-Hub-Signature-256", "")):
        log.warning("Rejected GitHub webhook with a bad signature from %s", request.META.get("REMOTE_ADDR"))
        return HttpResponseForbidden("Invalid signature.")

    event_name = request.headers.get("X-GitHub-Event", "")
    delivery = request.headers.get("X-GitHub-Delivery", "")
    if not delivery:
        return HttpResponseBadRequest("Missing delivery ID.")
    try:
        data = json.loads(body)
    except ValueError:
        return HttpResponseBadRequest("Body isn't JSON.")

    try:
        with transaction.atomic():
            WebhookDelivery.objects.create(provider=Provider.GITHUB, delivery_id=delivery[:100], event_name=event_name[:60])
            handled = _handle(config, event_name, data, delivery)
    except IntegrityError:
        return JsonResponse({"status": "duplicate"})
    return JsonResponse({"status": "ok", "handled": handled})


def _handle(config, event_name, data, delivery):
    common = _common(data)
    product = _product_for(config, common["repository"])
    emit(
        EventType.WEBHOOK_RECEIVED,
        product=product,
        provider="github",
        github_event=event_name,
        action=data.get("action", ""),
        delivery_id=delivery,
        **common,
    )
    if event_name == "ping":
        return "ping"

    if event_name == "issues" and data.get("action") == "opened":
        issue = data.get("issue") or {}
        emit(
            EventType.GITHUB_ISSUE_OPENED,
            product=product,
            **common,
            product_slug=product.slug if product else "",
            number=issue.get("number"),
            title=issue.get("title", ""),
            body=(issue.get("body") or "")[:MAX_BODY],
            url=issue.get("html_url", ""),
            author=(issue.get("user") or {}).get("login", ""),
            labels=[label.get("name", "") for label in issue.get("labels") or []],
        )
        return "issue_opened"

    if event_name == "pull_request" and data.get("action") == "closed":
        pr = data.get("pull_request") or {}
        if not pr.get("merged"):
            return "pr_closed_unmerged"
        emit(
            EventType.GITHUB_PR_MERGED,
            product=product,
            **common,
            product_slug=product.slug if product else "",
            number=pr.get("number"),
            title=pr.get("title", ""),
            body=(pr.get("body") or "")[:MAX_BODY],
            url=pr.get("html_url", ""),
            author=(pr.get("user") or {}).get("login", ""),
            labels=[label.get("name", "") for label in pr.get("labels") or []],
            branch=(pr.get("head") or {}).get("ref", ""),
            base_branch=(pr.get("base") or {}).get("ref", ""),
        )
        return "pr_merged"
    return "ignored"


