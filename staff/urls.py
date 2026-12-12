from django.urls import path

from . import views

app_name = "staff"

urlpatterns = [
    path("login/", views.login_view, name="login"),
    path("logout/", views.logout_view, name="logout"),
    path("", views.overview_view, name="overview"),
    path("users/", views.users_view, name="users"),
    path("users/<int:pk>/", views.user_detail_view, name="user_detail"),
    path("users/<int:pk>/pay-salary/", views.pay_salary_view, name="pay_salary"),
    path("salary-runs/", views.runs_view, name="runs"),
    path("salary-runs/<int:pk>/", views.run_detail_view, name="run_detail"),
    path("audit-log/", views.audit_log_view, name="audit_log"),
    path("settings/", views.settings_view, name="settings"),
]
