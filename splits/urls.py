from django.urls import path

from . import views

app_name = "splits"

urlpatterns = [
    path("", views.rules_view, name="rules"),
    path("new/", views.rule_create_view, name="rule_create"),
    path("<int:pk>/", views.rule_detail_view, name="rule_detail"),
    path("<int:pk>/activate/", views.rule_activate_view, name="rule_activate"),
    path("<int:pk>/edit/", views.rule_edit_view, name="rule_edit"),
    path("<int:pk>/toggle/", views.rule_toggle_view, name="rule_toggle"),
    path("<int:pk>/delete/", views.rule_delete_view, name="rule_delete"),
    path("run-now/", views.run_now_view, name="run_now"),
    path("history/", views.history_view, name="history"),
    path("history/<int:pk>/", views.execution_view, name="execution"),
    path("history/<int:pk>/check/", views.execution_check_view, name="execution_check"),
]
