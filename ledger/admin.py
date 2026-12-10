from django.contrib import admin

from .models import LedgerAccount, LedgerEntry, LedgerTransaction
from .money import format_naira
from .services import balance_of


@admin.register(LedgerAccount)
class LedgerAccountAdmin(admin.ModelAdmin):
    list_display = ("name", "kind", "user", "balance")
    list_filter = ("kind",)
    search_fields = ("name", "user__email")

    @admin.display(description="Balance")
    def balance(self, account):
        return format_naira(balance_of(account))


class LedgerEntryInline(admin.TabularInline):
    model = LedgerEntry
    extra = 0
    can_delete = False
    readonly_fields = ("account", "amount_kobo")

    def has_add_permission(self, request, obj=None):
        return False


@admin.register(LedgerTransaction)
class LedgerTransactionAdmin(admin.ModelAdmin):
    """Read-only: the ledger is only ever written by ledger.services."""

    list_display = ("reference", "description", "created_at")
    search_fields = ("reference", "description")
    readonly_fields = ("reference", "description", "created_at")
    inlines = [LedgerEntryInline]

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
