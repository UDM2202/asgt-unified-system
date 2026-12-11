import pytest

from apps.accounts.models import Role, User
from apps.products.models import Product
from apps.tasks import services
from apps.tasks.models import Project


@pytest.fixture
def sdh(db):
    return Product.objects.get(slug="sdh")


@pytest.fixture
def prepj(db):
    return Product.objects.get(slug="prep-j")


def make_user(email, role=Role.STAFF, products=(), **extra):
    user = User.objects.create_user(email, "a-long-test-password", full_name=email.split("@")[0].title(), role=role, **extra)
    if products:
        user.products.set(products)
    return user


@pytest.fixture
def admin(db):
    return make_user("admin@example.com", Role.ADMIN)


@pytest.fixture
def manager(db):
    return make_user("manager@example.com", Role.MANAGER)


@pytest.fixture
def staff(sdh):
    return make_user("staff@example.com", Role.STAFF, [sdh])


@pytest.fixture
def other_staff(prepj):
    return make_user("other@example.com", Role.STAFF, [prepj])


@pytest.fixture
def project(sdh, manager):
    return Project.objects.create(name="Load engine", key="LCE", product=sdh, owner=manager)


@pytest.fixture
def prepj_project(prepj, manager):
    return Project.objects.create(name="Question bank", key="QB", product=prepj, owner=manager)


@pytest.fixture
def task(project, manager, staff):
    return services.create_task(manager, project=project, title="Check deflection", assignee=staff)


@pytest.fixture
def client_for(client):
    def login(user):
        client.force_login(user)
        return client

    return login


@pytest.fixture
def htmx():
    return {"HTTP_HX_REQUEST": "true"}



@pytest.fixture(autouse=True)
def run_on_commit(monkeypatch):
    """Emails are queued with transaction.on_commit. Tests run inside a transaction that never
    commits, so run those callbacks straight away."""
    monkeypatch.setattr("django.db.transaction.on_commit", lambda func, using=None, robust=False: func())


@pytest.fixture(autouse=True)
def clear_cache():
    """Login throttling counts live in the cache; don't let them leak between tests."""
    from django.core.cache import cache

    cache.clear()
    yield
    cache.clear()
