import re
import secrets
from decimal import Decimal

from django.conf import settings
from django.db import models

REWARD_AMOUNT = Decimal("199.00")

# No 0/O or 1/I so codes are easy to read out over the phone.
CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
CODE_LENGTH = 6

UPI_RE = re.compile(r"^[A-Za-z0-9._-]{2,256}@[A-Za-z][A-Za-z0-9.-]{1,63}$")
IFSC_RE = re.compile(r"^[A-Z]{4}0[A-Z0-9]{6}$")


def _new_code():
    while True:
        code = "".join(secrets.choice(CODE_ALPHABET) for _ in range(CODE_LENGTH))
        if not Referrer.objects.filter(code=code).exists():
            return code


def mask_tail(value, keep=4):
    value = (value or "").strip()
    if not value:
        return ""
    return "••••" + value[-keep:]


class Referrer(models.Model):
    """A user who joined Refer & Earn: their code and where to send their rewards."""

    PAYOUT_UPI = "upi"
    PAYOUT_BANK = "bank"
    PAYOUT_CHOICES = [(PAYOUT_UPI, "UPI / GPay"), (PAYOUT_BANK, "Bank account")]

    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="referrer")
    code = models.CharField(max_length=12, unique=True, default=_new_code)
    payout_method = models.CharField(max_length=10, choices=PAYOUT_CHOICES, default=PAYOUT_UPI)
    upi_id = models.CharField(max_length=120, blank=True, help_text="UPI ID or GPay/PhonePe number")
    bank_holder_name = models.CharField(max_length=120, blank=True)
    bank_account_number = models.CharField(max_length=24, blank=True)
    bank_ifsc = models.CharField(max_length=11, blank=True)
    is_blocked = models.BooleanField(default=False, help_text="Blocked referrers' codes stop working.")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.code} ({self.user})"

    @property
    def payout_masked(self):
        """Safe to show the referrer: only the last few characters."""
        if self.payout_method == self.PAYOUT_BANK:
            return f"Bank a/c {mask_tail(self.bank_account_number)} · {self.bank_ifsc}"
        upi = self.upi_id or ""
        if "@" in upi:
            name, handle = upi.split("@", 1)
            return f"UPI {name[:2]}••••@{handle}"
        return f"UPI / GPay {mask_tail(upi)}"

    @property
    def payout_full(self):
        """Full details, for staff paying the reward."""
        if self.payout_method == self.PAYOUT_BANK:
            return f"Bank: {self.bank_holder_name} · A/c {self.bank_account_number} · IFSC {self.bank_ifsc}"
        return f"UPI / GPay: {self.upi_id}"

    @property
    def has_payout_details(self):
        if self.payout_method == self.PAYOUT_BANK:
            return bool(self.bank_holder_name and self.bank_account_number and self.bank_ifsc)
        return bool(self.upi_id)


class Referral(models.Model):
    """A new salon that registered with someone's code. One per salon."""

    STATUS_REGISTERED = "registered"  # salon signed up; waiting for approval / first payment
    STATUS_DUE = "due"  # salon's first payment arrived; we owe the reward
    STATUS_PAID = "paid"
    STATUS_CANCELLED = "cancelled"
    STATUS_CHOICES = [
        (STATUS_REGISTERED, "Registered"),
        (STATUS_DUE, "Reward due"),
        (STATUS_PAID, "Paid"),
        (STATUS_CANCELLED, "Cancelled"),
    ]

    referrer = models.ForeignKey(Referrer, on_delete=models.PROTECT, related_name="referrals")
    saloon = models.OneToOneField("saloons.Saloon", on_delete=models.CASCADE, related_name="referral")
    code_used = models.CharField(max_length=12)
    status = models.CharField(max_length=12, choices=STATUS_CHOICES, default=STATUS_REGISTERED, db_index=True)
    reward_amount = models.DecimalField(max_digits=8, decimal_places=2, default=REWARD_AMOUNT)
    first_payment = models.ForeignKey(
        "plans.SubscriptionPaymentHistory", null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    reward_due_at = models.DateTimeField(null=True, blank=True)
    paid_at = models.DateTimeField(null=True, blank=True)
    payout_reference = models.CharField(max_length=80, blank=True, help_text="UTR / transaction reference")
    paid_to = models.CharField(max_length=255, blank=True, help_text="Payout details used for this payment")
    paid_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    staff_note = models.CharField(max_length=255, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.saloon} via {self.code_used} ({self.status})"
