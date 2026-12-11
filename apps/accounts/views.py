from django.conf import settings
from django.contrib import messages
from django.contrib.auth import login
from django.contrib.auth import views as auth_views
from django.contrib.auth.decorators import login_required
from django.contrib.auth.tokens import default_token_generator
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.template.loader import render_to_string
from django.urls import reverse, reverse_lazy
from django.utils import timezone
from django.utils.encoding import force_bytes
from django.utils.http import url_has_allowed_host_and_scheme, urlsafe_base64_encode
from django.views.decorators.http import require_POST

from apps.core import audit
from apps.core.http import modal_done, toast_response
from apps.core.models import Notification
from apps.core.notify import notify
from apps.core.tasks import send_email
from apps.events.models import EventType
from apps.events.services import emit

from .forms import InviteForm, LoginForm, ProfileForm, SignupForm, UserAccessForm
from . import throttle
from .models import User
from .permissions import can_edit_user, manager_required

AUDIT_FIELDS = ["full_name", "email", "role", "is_active", "products"]


def _set_password_link(user, name):
    uid = urlsafe_base64_encode(force_bytes(user.pk))
    token = default_token_generator.make_token(user)
    return settings.SITE_URL + reverse(name, args=[uid, token])


# --------------------------------------------------------------------------- Auth


def login_view(request):
    if request.user.is_authenticated:
        return redirect(settings.LOGIN_REDIRECT_URL)
    form = LoginForm(request, data=request.POST or None)
    if request.method == "POST":
        email = request.POST.get("email", "")
        if throttle.is_locked(request, email):
            ctx = {
                "form": LoginForm(request, initial={"email": email}),
                "next": request.POST.get("next", ""),
                "locked_minutes": settings.LOGIN_LOCKOUT_MINUTES,
            }
            return render(request, "accounts/login.html", ctx, status=429)
        if form.is_valid():
            throttle.clear(request, email)
            login(request, form.user)
            next_url = request.POST.get("next") or request.GET.get("next")
            if next_url and url_has_allowed_host_and_scheme(next_url, {request.get_host()}, request.is_secure()):
                return redirect(next_url)
            return redirect(settings.LOGIN_REDIRECT_URL)
        throttle.record_failure(request, email)
    return render(request, "accounts/login.html", {"form": form, "next": request.GET.get("next", "")})


def signup(request):
    if request.user.is_authenticated:
        return redirect(settings.LOGIN_REDIRECT_URL)
    form = SignupForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            user = form.save()
            audit.record(None, "signup", user, after=audit.snapshot(user, AUDIT_FIELDS))
            emit(EventType.USER_SIGNED_UP, user_id=str(user.pk), email=user.email)
            team_url = reverse("accounts:team")
            for approver in User.objects.filter(is_active=True, role__in=["admin", "manager"]):
                notify(
                    approver,
                    kind=Notification.Kind.SIGNUP,
                    text=f"{user.full_name} signed up and is waiting for approval",
                    url=team_url,
                    email_subject=f"{user.full_name} is waiting for approval",
                )
        return redirect("accounts:signup_done")
    return render(request, "accounts/signup.html", {"form": form})


def signup_done(request):
    return render(request, "accounts/signup_done.html")


class PasswordResetView(auth_views.PasswordResetView):
    template_name = "accounts/password_reset.html"
    email_template_name = "emails/password_reset.txt"
    subject_template_name = "emails/password_reset_subject.txt"
    success_url = reverse_lazy("accounts:password_reset_done")
    extra_email_context = {"site_url": settings.SITE_URL}


class SetPasswordView(auth_views.PasswordResetConfirmView):
    """Used for both password resets and accepting an invite. Logs the person in afterwards."""

    template_name = "accounts/set_password.html"
    post_reset_login = True
    success_url = reverse_lazy("tasks:my_work")
    invite = False

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx["invite"] = self.invite
        return ctx

    def form_valid(self, form):
        response = super().form_valid(form)
        throttle.clear(self.request, form.user.email)  # proving you own the inbox lifts a login lockout
        messages.success(self.request, "Welcome to ASGT Hub." if self.invite else "Your password has been changed.")
        return response


@login_required
def profile(request):
    form = ProfileForm(request.POST or None, instance=request.user)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "Profile saved.")
        return redirect("accounts:profile")
    return render(request, "accounts/profile.html", {"form": form, "nav_section": None})


# --------------------------------------------------------------------------- Team


@login_required
@manager_required
def team(request):
    people = User.objects.prefetch_related("products").order_by("full_name")
    pending = [u for u in people if u.is_pending]
    active = [u for u in people if u.is_active]
    inactive = [u for u in people if not u.is_active and not u.is_pending]
    return render(
        request,
        "accounts/team.html",
        {"pending": pending, "active": active, "inactive": inactive, "nav_section": "team"},
    )


@login_required
@manager_required
def invite(request):
    form = InviteForm(request.POST or None, actor=request.user)
    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            user = form.save(commit=False)
            user.set_unusable_password()
            user.approved_at = timezone.now()
            user.save()
            form.save_m2m()
            audit.record(request.user, "invite", user, after=audit.snapshot(user, AUDIT_FIELDS))
            emit(EventType.USER_INVITED, actor=request.user, user_id=str(user.pk), email=user.email)
            body = render_to_string(
                "emails/invite.txt",
                {"user": user, "inviter": request.user, "link": _set_password_link(user, "accounts:invite_accept")},
            )
            transaction.on_commit(lambda: send_email.delay("You're invited to ASGT Hub", body, [user.email]))
        return modal_done(request, f"Invite sent to {user.email}")
    return render(request, "accounts/_invite_modal.html", {"form": form})


@login_required
@manager_required
def edit_user(request, pk):
    person = get_object_or_404(User, pk=pk)
    if not can_edit_user(request.user, person):
        raise PermissionDenied
    approving = person.is_pending
    form = UserAccessForm(request.POST or None, instance=person, actor=request.user)
    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            before = audit.snapshot(person, AUDIT_FIELDS)
            person = form.save(commit=False)
            if approving:
                person.is_active = True
                person.approved_at = timezone.now()
            person.save()
            form.save_m2m()
            after = audit.snapshot(person, AUDIT_FIELDS)
            audit.record(request.user, "approve" if approving else "update", person, before, after)
            if approving:
                emit(EventType.USER_APPROVED, actor=request.user, user_id=str(person.pk))
                body = render_to_string("emails/approved.txt", {"user": person, "site_url": settings.SITE_URL})
                transaction.on_commit(lambda: send_email.delay("Your ASGT Hub account is ready", body, [person.email]))
        return modal_done(request, f"{person.full_name} approved" if approving else "Changes saved")
    return render(request, "accounts/_user_modal.html", {"form": form, "person": person, "approving": approving})


@login_required
@manager_required
@require_POST
def set_active(request, pk):
    person = get_object_or_404(User, pk=pk)
    if not can_edit_user(request.user, person) or person.pk == request.user.pk:
        raise PermissionDenied
    activate = request.POST.get("active") == "1"
    before = audit.snapshot(person, AUDIT_FIELDS)
    person.is_active = activate
    if activate and not person.approved_at:
        person.approved_at = timezone.now()
    person.save(update_fields=["is_active", "approved_at"])
    audit.record(request.user, "activate" if activate else "deactivate", person, before, audit.snapshot(person, AUDIT_FIELDS))
    return modal_done(request, f"{person.full_name} {'reactivated' if activate else 'deactivated'}")


@login_required
@manager_required
@require_POST
def resend_invite(request, pk):
    person = get_object_or_404(User, pk=pk)
    if not can_edit_user(request.user, person) or not person.is_invited:
        raise PermissionDenied
    body = render_to_string(
        "emails/invite.txt",
        {"user": person, "inviter": request.user, "link": _set_password_link(person, "accounts:invite_accept")},
    )
    send_email.delay("You're invited to ASGT Hub", body, [person.email])
    return toast_response(f"Invite sent again to {person.email}")


@login_required
def people_json(request):
    """People the current user can @mention: everyone sharing a product with them."""
    from django.http import JsonResponse

    from .permissions import visible_product_ids

    qs = User.objects.filter(is_active=True)
    if request.user.role == "staff":
        qs = qs.filter(products__in=visible_product_ids(request.user)) | qs.filter(role__in=["admin", "manager"])
    data = [{"handle": u.handle, "name": u.full_name} for u in qs.distinct().order_by("full_name")]
    return JsonResponse(data, safe=False)
