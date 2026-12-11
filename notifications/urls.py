from django.urls import path

from . import views

app_name = "notifications"

urlpatterns = [
    path("", views.notifications_view, name="list"),
    path("read-all/", views.mark_all_read_view, name="read_all"),
    path("jobs/run/", views.run_jobs_view, name="run_jobs"),
]
