import logging

from django.db.models.signals import post_save
from django.dispatch import receiver

from plans.models import SubscriptionPaymentHistory

from .services import mark_reward_due

logger = logging.getLogger(__name__)


@receiver(post_save, sender=SubscriptionPaymentHistory, dispatch_uid="referrals_payment_saved")
def payment_saved(sender, instance, **kwargs):
    # Never let a referral problem break payment handling (webhooks must succeed).
    try:
        mark_reward_due(instance)
    except Exception:
        logger.exception("Could not update referral for payment %s", instance.pk)
