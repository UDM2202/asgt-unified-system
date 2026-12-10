from django.urls import path

from . import views

app_name = "automations"
urlpatterns = [
    path("automations/", views.rule_list, name="rule_list"),
    path("automations/new/", views.rule_create, name="rule_create"),
    path("automations/runs/", views.run_list, name="run_list"),
    path("automations/runs/<uuid:pk>/", views.run_detail, name="run_detail"),
    path("automations/runs/<uuid:pk>/retry/", views.run_retry, name="run_retry"),
    path("automations/<uuid:pk>/", views.rule_edit, name="rule_edit"),
    path("automations/<uuid:pk>/toggle/", views.rule_toggle, name="rule_toggle"),
    path("automations/<uuid:pk>/delete/", views.rule_delete, name="rule_delete"),
]
