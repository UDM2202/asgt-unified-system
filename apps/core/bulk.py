"""Quiet mode for bulk imports.

Inside `with importing():` writes still go through services (audit log, events), but nobody is notified and
automations don't run. Events are tagged `imported` so it's clear afterwards where they came from.
"""

from contextlib import contextmanager
from contextvars import ContextVar

bulk_import = ContextVar("bulk_import", default=False)


@contextmanager
def importing():
    token = bulk_import.set(True)
    try:
        yield
    finally:
        bulk_import.reset(token)
