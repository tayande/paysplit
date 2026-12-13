from django.contrib.auth import views as auth_views
from django.urls import path, reverse_lazy

from config.ratelimit import limit_posts

from . import views
from .forms import AlertingSetPasswordForm, CustomerPasswordResetForm

# At most 5 password reset requests per hour from one connection (scope §6 rate limiting)
reset_limit = limit_posts(
    "password_reset", limit=5, window_seconds=60 * 60,
    message="Too many password reset requests from this connection. Please wait an hour and try again.",
)

app_name = "accounts"

urlpatterns = [
    path("signup/", views.signup_view, name="signup"),
    path("verify-email/", views.verify_email_view, name="verify_email"),
    path("verify-email/resend/", views.resend_code_view, name="resend_code"),
    path("login/", views.login_view, name="login"),
    path("logout/", views.logout_view, name="logout"),
    path("welcome/", views.welcome_view, name="welcome"),
    path("onboarding/", views.onboarding_profile_view, name="onboarding_profile"),
    path(
        "password-reset/",
        reset_limit(auth_views.PasswordResetView.as_view(
            template_name="accounts/password_reset_form.html",
            form_class=CustomerPasswordResetForm,
            email_template_name="accounts/emails/password_reset.txt",
            subject_template_name="accounts/emails/password_reset_subject.txt",
            success_url=reverse_lazy("accounts:password_reset_done"),
        )),
        name="password_reset",
    ),
    path(
        "password-reset/sent/",
        auth_views.PasswordResetDoneView.as_view(template_name="accounts/password_reset_done.html"),
        name="password_reset_done",
    ),
    path(
        "reset/<uidb64>/<token>/",
        auth_views.PasswordResetConfirmView.as_view(
            template_name="accounts/password_reset_confirm.html",
            form_class=AlertingSetPasswordForm,  # sends the password-changed alert
            success_url=reverse_lazy("accounts:password_reset_complete"),
        ),
        name="password_reset_confirm",
    ),
    path(
        "reset/done/",
        auth_views.PasswordResetCompleteView.as_view(template_name="accounts/password_reset_complete.html"),
        name="password_reset_complete",
    ),
]