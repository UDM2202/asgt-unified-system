from django.urls import path

from . import github, views

app_name = "integrations"
urlpatterns = [
    path("integrations/", views.index, name="index"),
    path("integrations/<str:provider>/", views.save, name="save"),
    path("integrations/<str:provider>/test/", views.test, name="test"),
    path("hooks/github/", github.webhook, name="github_webhook"),
]
