from django.urls import path

from . import views

app_name = "destinations"

urlpatterns = [
    path("", views.destinations_view, name="list"),
    path("wallets/new/", views.wallet_create_view, name="wallet_create"),
    path("wallets/<int:pk>/", views.wallet_detail_view, name="wallet_detail"),
]
