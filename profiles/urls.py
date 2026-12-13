from django.urls import path

from . import views

app_name = "profiles"

urlpatterns = [
    path("", views.profile_view, name="profile"),
    path("export/", views.export_view, name="export"),
    path("close/", views.close_account_view, name="close"),
]
