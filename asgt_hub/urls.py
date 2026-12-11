from django.contrib import admin
from django.urls import include, path

from apps.core.views import healthz

urlpatterns = [
    path("django-admin/", admin.site.urls),
    path("healthz", healthz),
    path("", include("apps.accounts.urls")),
    path("", include("apps.core.urls")),
    path("", include("apps.tasks.urls")),
    path("", include("apps.automations.urls")),
    path("", include("apps.integrations.urls")),
    path("", include("apps.reports.urls")),
]

