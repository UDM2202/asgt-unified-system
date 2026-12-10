import pytest
from django.core.management import CommandError, call_command

from apps.accounts.models import User
from apps.events.models import Event
from apps.tasks.models import Project, Task


def test_seed_demo_builds_data(db, settings):
    settings.DEBUG = True
    call_command("seed_demo")
    assert User.objects.filter(email__endswith="demo.asgt.local", is_active=True).count() == 3
    assert Project.objects.count() == 5
    assert Task.objects.filter(parent__isnull=False).exists()
    assert Event.objects.count() > 20
    with pytest.raises(CommandError):
        call_command("seed_demo")
    call_command("seed_demo", "--reset")
    assert Project.objects.count() == 5


def test_seed_demo_refuses_without_debug(db, settings):
    settings.DEBUG = False
    with pytest.raises(CommandError):
        call_command("seed_demo")
