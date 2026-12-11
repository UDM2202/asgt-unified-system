from django.urls import path

from . import views

app_name = "reports"
urlpatterns = [
    path("dashboard/", views.dashboard, name="dashboard"),
    path("reports/weekly/", views.weekly, name="weekly"),
    path("reports/tasks.csv", views.tasks_csv, name="tasks_csv"),
]
