from django.urls import path

from . import views

app_name = "payments"

urlpatterns = [
    path("salary-account/", views.salary_account_view, name="salary_account"),
    path("salary-account/check/", views.sync_view, name="sync"),
    path("salary-account/retry/", views.retry_view, name="retry"),
    path("webhooks/hepaid/", views.hepaid_webhook_view, name="hepaid_webhook"),
]
