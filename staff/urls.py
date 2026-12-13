from django.contrib.auth import views as auth_views
from django.urls import path, reverse_lazy

from accounts.forms import AlertingSetPasswordForm
from config.ratelimit import limit_posts

from . import views
from .forms import StaffPasswordResetForm

# At most 5 password reset requests per hour from one connection (scope §6 rate limiting)
reset_limit = limit_posts(
    "password_reset", limit=5, window_seconds=60 * 60,
    message="Too many password reset requests from this connection. Please wait an hour and try again.",
)

app_name = "staff"

urlpatterns = [
    path("login/", views.login_view, name="login"),
    path("logout/", views.logout_view, name="logout"),
    # Admin forgot password (PRD FR-29): the customer reset pages, but for staff accounts and ending on the staff login
    path(
        "password-reset/",
        reset_limit(auth_views.PasswordResetView.as_view(
            template_name="accounts/password_reset_form.html",
            form_class=StaffPasswordResetForm,
            email_template_name="accounts/emails/password_reset.txt",
            subject_template_name="accounts/emails/password_reset_subject.txt",
            success_url=reverse_lazy("staff:password_reset_done"),
            extra_context={"login_url": "staff:login"},
            extra_email_context={"confirm_url": "staff:password_reset_confirm"},
        )),
        name="password_reset",
    ),
    path(
        "password-reset/sent/",
        auth_views.PasswordResetDoneView.as_view(
            template_name="accounts/password_reset_done.html", extra_context={"login_url": "staff:login"}
        ),
        name="password_reset_done",
    ),
    path(
        "reset/<uidb64>/<token>/",
        auth_views.PasswordResetConfirmView.as_view(
            template_name="accounts/password_reset_confirm.html",
            form_class=AlertingSetPasswordForm,  # sends the password-changed alert
            success_url=reverse_lazy("staff:password_reset_complete"),
            extra_context={"reset_url": "staff:password_reset"},
        ),
        name="password_reset_confirm",
    ),
    path(
        "reset/done/",
        auth_views.PasswordResetCompleteView.as_view(
            template_name="accounts/password_reset_complete.html", extra_context={"login_url": "staff:login"}
        ),
        name="password_reset_complete",
    ),
    path("", views.overview_view, name="overview"),
    path("users/", views.users_view, name="users"),
    path("users/<int:pk>/", views.user_detail_view, name="user_detail"),
    path("users/<int:pk>/pay-salary/", views.pay_salary_view, name="pay_salary"),
    path("salary-transactions/", views.salary_list_view, name="salaries"),
    path("salary-transactions/<int:pk>/", views.salary_detail_view, name="salary_detail"),
    path("needs-attention/", views.alerts_view, name="alerts"),
    path("audit-log/", views.audit_log_view, name="audit_log"),
    path("settings/", views.settings_view, name="settings"),
]
