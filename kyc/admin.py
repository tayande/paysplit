from django.contrib import admin

from .models import KycVerification


@admin.register(KycVerification)
class KycVerificationAdmin(admin.ModelAdmin):
    list_display = ("user", "id_type", "id_number_masked", "status", "liveness_score", "match_confidence", "created_at")
    list_filter = ("status", "id_type", "provider")
    search_fields = ("user__email",)
    # Verification records are an audit trail: viewable, never edited by hand
    readonly_fields = [field.name for field in KycVerification._meta.fields]

    def has_add_permission(self, request):
        return False
