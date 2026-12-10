from django.db.models import Prefetch


def app_shell(request):
    user = getattr(request, "user", None)
    if not user or not user.is_authenticated:
        return {}
    from apps.accounts.models import User
    from apps.accounts.permissions import is_admin, is_manager, visible_products
    from apps.tasks.models import Project

    active_projects = Project.objects.exclude(status=Project.Status.ARCHIVED).order_by("name")
    products = visible_products(user).prefetch_related(
        Prefetch("projects", queryset=active_projects, to_attr="nav_projects")
    )
    manager = is_manager(user)
    return {
        "nav_products": products,
        "is_manager": manager,
        "is_admin": is_admin(user),
        "unread_notifications": user.notifications.filter(read_at__isnull=True).exists(),
        "pending_signups": User.objects.pending().count() if manager else 0,
        "theme_choices": [("system", "System", "monitor"), ("light", "Light", "sun"), ("dark", "Dark", "moon")],
    }
