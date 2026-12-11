from django.urls import path

from . import views

app_name = "dashboard"

urlpatterns = [
    path("", views.dashboard_view, name="home"),
    path("setup/close/", views.setup_close_view, name="setup_close"),
    path("setup/<str:step>/", views.setup_view, name="setup"),
]
