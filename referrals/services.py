"""Refer & Earn rules: linking a new salon to a code, and marking the reward due."""
import logging

from django.db import transaction
from django.utils import timezone

from .models import Referral, Referrer

logger = logging.getLogger(__name__)

SESSION_KEY = "referral_code"
COOKIE_NAME = "elegentra_ref"
COOKIE_MAX_AGE = 60 * 60 * 24 * 30  # a link keeps working for 30 days

# The ₹1–₹5 autopay authorisation is not a real payment; only a full month counts.
MIN_QUALIFYING_PAYMENT = 499


def normalize_code(raw):
    return "".join(ch for ch in (raw or "").upper() if ch.isalnum())[:12]


def find_referrer(code):
    code = normalize_code(code)
    if not code:
        return None
    return Referrer.objects.select_related("user").filter(code=code, is_blocked=False).first()


def pending_code(request):
    """A code remembered from a referral link (session first, then the cookie)."""
    return normalize_code(request.session.get(SESSION_KEY) or request.COOKIES.get(COOKIE_NAME, ""))


def can_attach(saloon):
    """Only brand-new salons: not yet approved and never paid."""
    from saloons.models import Saloon

    if saloon is None or Referral.objects.filter(saloon=saloon).exists():
        return False
    if saloon.approval_status == Saloon.APPROVAL_APPROVED:
        return False
    return not saloon.subscription_payments.exists()


def attach_referral(saloon, code):
    """
    Link a new salon to the code's owner. Returns (referral, error_message).
    An empty code is not an error: (None, "").
    """
    code = normalize_code(code)
    if not code:
        return None, ""
    referrer = find_referrer(code)
    if referrer is None:
        return None, "That referral code isn't valid. Check it or leave the box empty."
    if referrer.user_id == saloon.owner_id:
        return None, "You can't use your own referral code."
    if not can_attach(saloon):
        return None, ""
    referral, _ = Referral.objects.get_or_create(
        saloon=saloon, defaults={"referrer": referrer, "code_used": code}
    )
    return referral, ""


def mark_reward_due(payment):
    """Called for every saved payment; the salon's first full successful payment makes the reward due."""
    from plans.models import SubscriptionPaymentHistory

    if payment.payment_status != SubscriptionPaymentHistory.STATUS_SUCCESS:
        return None
    if payment.amount is None or payment.amount < MIN_QUALIFYING_PAYMENT:
        return None
    saloon = payment.saloon
    if saloon is None or saloon.is_test_saloon:
        return None
    with transaction.atomic():
        referral = (
            Referral.objects.select_for_update()
            .filter(saloon=saloon, status=Referral.STATUS_REGISTERED)
            .first()
        )
        if referral is None:
            return None
        referral.status = Referral.STATUS_DUE
        referral.first_payment = payment
        referral.reward_due_at = timezone.now()
        referral.save(update_fields=["status", "first_payment", "reward_due_at", "updated_at"])
    logger.info("Referral reward due: referral=%s saloon=%s", referral.pk, saloon.pk)
    return referral


def progress(referral):
    """Where the referred salon is, in words the referrer understands."""
    from saloons.models import Saloon

    saloon = referral.saloon
    if referral.status == Referral.STATUS_PAID:
        return {"step": 4, "label": "Paid to you", "tone": "paid"}
    if referral.status == Referral.STATUS_DUE:
        return {"step": 3, "label": "Salon paid · your ₹{} arrives in 1–2 days".format(int(referral.reward_amount)), "tone": "due"}
    if referral.status == Referral.STATUS_CANCELLED:
        return {"step": 0, "label": "Not eligible", "tone": "off"}
    if saloon.approval_status == Saloon.APPROVAL_REJECTED:
        return {"step": 1, "label": "Not approved yet", "tone": "off"}
    if saloon.approval_status == Saloon.APPROVAL_APPROVED:
        return {"step": 2, "label": "Live on free trial · earning paid 1–2 days after their first payment", "tone": "wait"}
    return {"step": 1, "label": "Registered · waiting for approval", "tone": "wait"}
