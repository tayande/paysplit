from django.urls import path

from . import views

app_name = "kyc"

urlpatterns = [
    path("identity/", views.identity_view, name="identity"),
    path("liveness/", views.liveness_view, name="liveness"),
]
