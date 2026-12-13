from django.urls import path

from . import views

app_name = "destinations"

urlpatterns = [
    path("", views.destinations_view, name="list"),
    path("wallets/new/", views.wallet_create_view, name="wallet_create"),
    path("wallets/<int:pk>/", views.wallet_detail_view, name="wallet_detail"),
    path("wallets/<int:pk>/edit/", views.wallet_edit_view, name="wallet_edit"),
    path("wallets/<int:pk>/move/", views.wallet_move_view, name="wallet_move"),
    path("wallets/<int:pk>/remove/", views.wallet_remove_view, name="wallet_remove"),
    path("beneficiaries/new/", views.beneficiary_create_view, name="beneficiary_create"),
    path("beneficiaries/lookup/", views.account_lookup_view, name="account_lookup"),
    path("beneficiaries/<int:pk>/", views.beneficiary_detail_view, name="beneficiary_detail"),
    path("beneficiaries/<int:pk>/edit/", views.beneficiary_edit_view, name="beneficiary_edit"),
    path("beneficiaries/<int:pk>/remove/", views.beneficiary_remove_view, name="beneficiary_remove"),
]
