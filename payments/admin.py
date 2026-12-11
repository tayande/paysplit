from django.contrib import admin

from .models import SalaryAccount, SalaryCredit, WebhookEvent


@admin.register(SalaryAccount)
class SalaryAccountAdmin(admin.ModelAdmin):
    list_display = ("user", "bank_name", "account_number", "status", "last_synced_at", "created_at")
    list_filter = ("status", "provider")
    search_fields = ("user__email", "account_number", "reference")
    readonly_fields = [field.name for field in SalaryAccount._meta.fields]


@admin.register(SalaryCredit)
class SalaryCreditAdmin(admin.ModelAdmin):
    list_display = ("provider_credit_id", "salary_account", "amount_kobo", "fee_kobo", "paid_at", "recorded_at")
    search_fields = ("provider_credit_id", "salary_account__user__email")
    readonly_fields = [field.name for field in SalaryCredit._meta.fields]


@admin.register(WebhookEvent)
class WebhookEventAdmin(admin.ModelAdmin):
    list_display = ("event_type", "event_id", "provider", "received_at")
    list_filter = ("event_type", "provider")
    readonly_fields = [field.name for field in WebhookEvent._meta.fields]
