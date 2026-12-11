from django.contrib import admin

from ledger.money import format_naira

from .models import Beneficiary, Wallet
from .services import wallet_balance


@admin.register(Wallet)
class WalletAdmin(admin.ModelAdmin):
    list_display = ("name", "user", "category", "balance", "created_at")
    list_filter = ("category",)
    search_fields = ("name", "user__email")
    readonly_fields = ("ledger_account",)

    @admin.display(description="Balance")
    def balance(self, wallet):
        return format_naira(wallet_balance(wallet))


@admin.register(Beneficiary)
class BeneficiaryAdmin(admin.ModelAdmin):
    list_display = ("name", "user", "bank_name", "masked_account_number", "category", "archived_at")
    list_filter = ("category", "bank_name")
    search_fields = ("name", "account_name", "user__email")
    # Only the last 4 digits appear in lists; the full number shows on the detail form for support work
