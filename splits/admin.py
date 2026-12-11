from django.contrib import admin

from .models import SplitExecution, SplitItem, SplitRule


@admin.register(SplitRule)
class SplitRuleAdmin(admin.ModelAdmin):
    list_display = ("user", "wallet", "beneficiary", "amount_type", "fixed_kobo", "percent", "priority", "status")
    list_filter = ("status", "amount_type")
    search_fields = ("user__email",)
    readonly_fields = [field.name for field in SplitRule._meta.fields]


class SplitItemInline(admin.TabularInline):
    model = SplitItem
    extra = 0
    can_delete = False
    readonly_fields = [field.name for field in SplitItem._meta.fields]


@admin.register(SplitExecution)
class SplitExecutionAdmin(admin.ModelAdmin):
    list_display = ("user", "salary_kobo", "status", "trigger", "created_at", "finished_at")
    list_filter = ("status", "trigger")
    search_fields = ("user__email",)
    readonly_fields = [field.name for field in SplitExecution._meta.fields]
    inlines = [SplitItemInline]
