import os

from django.contrib import admin
from django.urls import include, path
from django.views.generic import TemplateView

urlpatterns = [
    path(
        "",
        TemplateView.as_view(
            template_name="landing.html",
            extra_context={"support_email": os.environ.get("SUPPORT_EMAIL", "")},
        ),
        name="landing",
    ),
    path("accounts/", include("accounts.urls")),
    path("destinations/", include("destinations.urls")),
    path("kyc/", include("kyc.urls")),
    path("payments/", include("payments.urls")),
    path("split-rules/", include("splits.urls")),
    path("notifications/", include("notifications.urls")),
    path("transactions/", include("transactions.urls")),
    path("dashboard/", include("dashboard.urls")),
    path("profile/", include("profiles.urls")),
    path("health/", include("health.urls")),  # for Render and uptime monitors
    path("staff/", include("staff.urls")),
    path("admin/", admin.site.urls),
]
# A branded 500 page that shows the request id (404, 403, 400 use the templates of the same name)
handler500 = "config.views.server_error"
