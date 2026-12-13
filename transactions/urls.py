from django.urls import path

from . import views

app_name = "transactions"

urlpatterns = [
    path("", views.transactions_view, name="list"),
    path("statement.csv", views.statement_csv_view, name="statement"),
    path("statement.pdf", views.statement_pdf_view, name="statement_pdf"),
    path("<str:reference>/", views.receipt_view, name="receipt"),
    path("<str:reference>/receipt.pdf", views.receipt_pdf_view, name="receipt_pdf"),
]
