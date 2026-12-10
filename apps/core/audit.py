"""Helpers for writing the audit log. Call these from service functions, not views."""

import datetime
import decimal
import uuid

from django.db import models

from .models import AuditLog


def _jsonable(value):
    if isinstance(value, (uuid.UUID, decimal.Decimal)):
        return str(value)
    if isinstance(value, (datetime.date, datetime.datetime)):
        return value.isoformat()
    if isinstance(value, models.Model):
        return str(value.pk)
    if isinstance(value, (list, tuple, set)):
        return sorted(_jsonable(v) for v in value)
    return value


def snapshot(obj, fields):
    """Return a JSON-safe dict of the given fields. FK fields are stored as ids."""
    data = {}
    for name in fields:
        field = obj._meta.get_field(name)
        if field.many_to_many:
            pks = list(getattr(obj, name).values_list("pk", flat=True)) if not obj._state.adding else []
            data[name] = _jsonable(pks)
        elif field.is_relation:
            data[name] = _jsonable(getattr(obj, field.attname))
        else:
            data[name] = _jsonable(getattr(obj, name))
    return data


def diff(before, after):
    """Keys whose values differ between two snapshots."""
    return {k for k in after if before.get(k) != after.get(k)}


def record(user, action, obj, before=None, after=None):
    return AuditLog.objects.create(
        user=user if user and user.is_authenticated else None,
        action=action,
        object_type=obj._meta.label_lower,
        object_id=str(obj.pk),
        object_repr=str(obj)[:200],
        before=before,
        after=after,
    )
