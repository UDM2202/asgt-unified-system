"""Role checks. Admin: everything. Manager: all products, people and projects. Staff: own products only."""

from functools import wraps

from django.core.exceptions import PermissionDenied

from .models import Role


def is_admin(user):
    return bool(user and user.is_authenticated and (user.is_superuser or user.role == Role.ADMIN))


def is_manager(user):
    """Manager or above."""
    return is_admin(user) or bool(user and user.is_authenticated and user.role == Role.MANAGER)


def visible_products(user):
    from apps.products.models import Product

    if is_manager(user):
        return Product.objects.all()
    return user.products.all()


def visible_product_ids(user):
    if not hasattr(user, "_visible_product_ids"):
        user._visible_product_ids = set(visible_products(user).values_list("pk", flat=True))
    return user._visible_product_ids


def can_manage_users(user):
    return is_manager(user)


def can_edit_user(actor, target):
    """Managers can manage Staff (and themselves); only Admins touch other Managers or Admins."""
    if is_admin(actor):
        return True
    return is_manager(actor) and (target.role == Role.STAFF or target.pk == actor.pk)


def can_assign_role(actor, role):
    return is_admin(actor) or (is_manager(actor) and role == Role.STAFF)


def manager_required(view):
    @wraps(view)
    def wrapper(request, *args, **kwargs):
        if not is_manager(request.user):
            raise PermissionDenied
        return view(request, *args, **kwargs)

    return wrapper


def admin_required(view):
    @wraps(view)
    def wrapper(request, *args, **kwargs):
        if not is_admin(request.user):
            raise PermissionDenied
        return view(request, *args, **kwargs)

    return wrapper
