import re

from django.core import mail
from django.urls import reverse

from apps.accounts.models import Role, User
from apps.core.models import Notification
from apps.events.models import Event, EventType


def test_login_and_logout(client, staff):
    response = client.post(reverse("accounts:login"), {"email": "STAFF@example.com", "password": "a-long-test-password"})
    assert response.status_code == 302
    assert client.get(reverse("tasks:my_work")).status_code == 200
    client.post(reverse("accounts:logout"))
    assert client.get(reverse("tasks:my_work")).status_code == 302


def test_login_wrong_password(client, staff):
    response = client.post(reverse("accounts:login"), {"email": staff.email, "password": "nope"})
    assert "don&#x27;t match" in response.content.decode()


def test_login_rejects_open_redirect(client, staff):
    response = client.post(
        reverse("accounts:login"),
        {"email": staff.email, "password": "a-long-test-password", "next": "https://evil.example.com/"},
    )
    assert response["Location"] == reverse("tasks:my_work")


def test_signup_creates_pending_user_and_tells_managers(client, manager, admin):
    response = client.post(
        reverse("accounts:signup"),
        {"full_name": "New Hire", "email": "New@Example.com", "password": "correct-horse-battery"},
    )
    assert response.status_code == 302
    user = User.objects.get(email="new@example.com")
    assert user.is_pending and user.role == Role.STAFF
    assert Notification.objects.filter(kind="signup").count() == 2
    assert len(mail.outbox) == 2
    assert Event.objects.filter(type=EventType.USER_SIGNED_UP).exists()

    # Pending people get a clear message instead of a generic failure.
    response = client.post(reverse("accounts:login"), {"email": "new@example.com", "password": "correct-horse-battery"})
    assert "waiting for approval" in response.content.decode()


def test_manager_approves_signup_with_products(client_for, manager, sdh, htmx):
    pending = User.objects.create_user("p@example.com", "a-long-test-password", full_name="P", is_active=False)
    c = client_for(manager)
    response = c.post(
        reverse("accounts:edit_user", args=[pending.pk]),
        {"full_name": "P Person", "role": "staff", "products": [sdh.pk]},
        **htmx,
    )
    assert response.status_code == 204
    pending.refresh_from_db()
    assert pending.is_active and pending.approved_at
    assert list(pending.products.all()) == [sdh]
    assert mail.outbox[-1].to == ["p@example.com"]


def test_manager_cannot_create_admins(client_for, manager, htmx):
    c = client_for(manager)
    response = c.post(
        reverse("accounts:invite"), {"full_name": "Boss", "email": "boss@example.com", "role": "admin"}, **htmx
    )
    assert response.status_code == 200  # form re-rendered with an error
    assert not User.objects.filter(email="boss@example.com").exists()


def test_invite_flow_sets_password_and_logs_in(client_for, client, admin, sdh, htmx):
    c = client_for(admin)
    response = c.post(
        reverse("accounts:invite"),
        {"full_name": "Invited Person", "email": "inv@example.com", "role": "staff", "products": [sdh.pk]},
        **htmx,
    )
    assert response.status_code == 204
    user = User.objects.get(email="inv@example.com")
    assert user.is_invited
    link = re.search(r"http://testserver(/accounts/invite/\S+)", mail.outbox[-1].body).group(1)

    c.logout()
    response = client.get(link, follow=True)  # Django swaps the token into the session and redirects
    assert response.status_code == 200
    response = client.post(
        response.redirect_chain[-1][0], {"new_password1": "brand-new-pass-99", "new_password2": "brand-new-pass-99"}
    )
    assert response.status_code == 302
    user.refresh_from_db()
    assert user.has_usable_password()


def test_deactivate_user(client_for, admin, staff, htmx):
    c = client_for(admin)
    c.post(reverse("accounts:set_active", args=[staff.pk]), {"active": "0"}, **htmx)
    staff.refresh_from_db()
    assert not staff.is_active


def test_people_json_for_mentions(client_for, staff, manager, other_staff):
    data = client_for(staff).get(reverse("accounts:people_json")).json()
    handles = {p["handle"] for p in data}
    assert staff.handle in handles and manager.handle in handles
    assert other_staff.handle not in handles  # different product
