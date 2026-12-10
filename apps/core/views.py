from django.contrib.auth.decorators import login_required
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from .models import Notification


@login_required
def notifications(request):
    items = list(request.user.notifications.select_related("actor")[:20])
    return render(request, "core/_notifications.html", {"items": items})


@login_required
def notification_open(request, pk):
    note = get_object_or_404(Notification, pk=pk, recipient=request.user)
    if not note.read_at:
        note.read_at = timezone.now()
        note.save(update_fields=["read_at"])
    return redirect(note.url or "tasks:my_work")


@login_required
@require_POST
def notifications_read_all(request):
    request.user.notifications.filter(read_at__isnull=True).update(read_at=timezone.now())
    response = render(request, "core/_notifications.html", {"items": request.user.notifications.all()[:20]})
    response["HX-Trigger"] = "notificationsRead"
    return response


def healthz(request):
    return HttpResponse("ok", content_type="text/plain")
