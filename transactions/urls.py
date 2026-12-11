from django.urls import path

from . import views

app_name = "transactions"

urlpatterns = [
    path("", views.transactions_view, name="list"),
    path("statement.csv", views.statement_csv_view, name="statement"),
    path("<str:reference>/", views.receipt_view, name="receipt"),
]
