from django.contrib import admin

from .models import Referral, Referrer


@admin.register(Referrer)
class ReferrerAdmin(admin.ModelAdmin):
    list_display = ("code", "user", "payout_method", "is_blocked", "created_at")
    search_fields = ("code", "user__email", "upi_id", "bank_account_number")
    list_filter = ("payout_method", "is_blocked")


@admin.register(Referral)
class ReferralAdmin(admin.ModelAdmin):
    list_display = ("saloon", "referrer", "status", "reward_amount", "reward_due_at", "paid_at", "payout_reference")
    list_filter = ("status",)
    search_fields = ("code_used", "saloon__name", "referrer__user__email", "payout_reference")
    raw_id_fields = ("saloon", "referrer", "first_payment", "paid_by")
