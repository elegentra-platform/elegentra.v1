import hashlib
import hmac
import json
import os
from datetime import timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from plans.billing import assign_subscription_trial_on_approval
from plans.models import SaloonSubscription, SubscriptionPaymentHistory
from saloons.models import Saloon

from .models import Referral, Referrer
from .services import COOKIE_NAME, attach_referral, progress

User = get_user_model()


def make_user(name):
    return User.objects.create_user(username=name, email=f"{name}@example.com", password="pass12345")


class PayoutAndShareTests(TestCase):
    def setUp(self):
        self.user = make_user("riya")
        self.client.login(username="riya", password="pass12345")

    def test_login_required(self):
        self.client.logout()
        response = self.client.get(reverse("refer_home"))
        self.assertEqual(response.status_code, 302)
        self.assertIn(reverse("account_login"), response.url)

    def test_asks_for_payout_details_first(self):
        response = self.client.get(reverse("refer_home"))
        self.assertTemplateUsed(response, "referrals/payout_form.html")
        self.assertFalse(Referrer.objects.exists())

    def test_upi_number_creates_code_and_link(self):
        response = self.client.post(reverse("refer_home"), {"payout_method": "upi", "upi_id": "98765 43210", "agree": "on"})
        self.assertRedirects(response, reverse("refer_home"))
        referrer = Referrer.objects.get(user=self.user)
        self.assertEqual(referrer.upi_id, "9876543210")
        self.assertEqual(len(referrer.code), 6)
        page = self.client.get(reverse("refer_home"))
        self.assertTemplateUsed(page, "referrals/refer_home.html")
        self.assertContains(page, referrer.code)
        self.assertContains(page, f"/r/{referrer.code}/")
        self.assertContains(page, "wa.me")
        # Full number is never shown back to the user.
        self.assertNotContains(page, "9876543210")
        self.assertContains(page, "••••3210")

    def test_bank_account_must_match_and_ifsc_valid(self):
        response = self.client.post(reverse("refer_home"), {
            "payout_method": "bank", "bank_holder_name": "Riya Nair",
            "bank_account_number": "123456789012", "bank_account_number_confirm": "123456789099",
            "bank_ifsc": "sbin0001234", "agree": "on",
        })
        self.assertContains(response, "don&#x27;t match")
        self.assertFalse(Referrer.objects.exists())

        self.client.post(reverse("refer_home"), {
            "payout_method": "bank", "bank_holder_name": "Riya Nair",
            "bank_account_number": "123456789012", "bank_account_number_confirm": "123456789012",
            "bank_ifsc": "sbin0001234", "agree": "on",
        })
        referrer = Referrer.objects.get(user=self.user)
        self.assertEqual(referrer.bank_ifsc, "SBIN0001234")
        self.assertIn("••••9012", referrer.payout_masked)

    def test_bad_upi_and_missing_consent_rejected(self):
        response = self.client.post(reverse("refer_home"), {"payout_method": "upi", "upi_id": "hello"})
        self.assertContains(response, "Enter a UPI ID")
        self.assertContains(response, "Please accept")
        self.assertFalse(Referrer.objects.exists())

    def test_payout_details_can_be_changed(self):
        Referrer.objects.create(user=self.user, upi_id="riya@okaxis")
        self.assertTemplateUsed(self.client.get(reverse("refer_home") + "?edit=payout"), "referrals/payout_form.html")
        self.client.post(reverse("refer_home") + "?edit=payout", {"payout_method": "upi", "upi_id": "riya@ybl", "agree": "on"})
        self.assertEqual(Referrer.objects.get(user=self.user).upi_id, "riya@ybl")

    def test_account_page_links_to_refer_and_earn(self):
        self.assertContains(self.client.get(reverse("public_account")), reverse("refer_home"))


class ReferralFlowTests(TestCase):
    def setUp(self):
        self.ref_user = make_user("arun")
        self.referrer = Referrer.objects.create(user=self.ref_user, upi_id="arun@okaxis")
        self.owner = make_user("owner")
        self.saloon = Saloon.objects.create(owner=self.owner, name="Glow Studio", whatsapp_number="+919811111111",
                                            is_whatsapp_verified=True, registration_step=1)

    def test_link_remembers_code_and_opens_partner_page(self):
        response = self.client.get(reverse("referral_link", args=[self.referrer.code.lower()]))
        self.assertRedirects(response, reverse("landing_partner"), fetch_redirect_response=False)
        self.assertEqual(response.cookies[COOKIE_NAME].value, self.referrer.code)

    def test_unknown_code_is_ignored(self):
        response = self.client.get(reverse("referral_link", args=["NOPE99"]))
        self.assertNotIn(COOKIE_NAME, response.cookies)

    def test_onboarding_prefills_code_from_link(self):
        self.client.login(username="owner", password="pass12345")
        self.client.get(reverse("referral_link", args=[self.referrer.code]))
        response = self.client.get(reverse("saloon_onboarding_step_one"))
        self.assertContains(response, 'name="referral_code"')
        self.assertContains(response, f'value="{self.referrer.code}"')

    def test_onboarding_rejects_invalid_code(self):
        self.client.login(username="owner", password="pass12345")
        response = self.client.post(reverse("saloon_onboarding_step_one"), {"referral_code": "ZZZZZZ"})
        self.assertContains(response, "referral code isn")
        self.assertFalse(Referral.objects.exists())

    def test_attach_once_and_no_self_referral(self):
        referral, error = attach_referral(self.saloon, self.referrer.code)
        self.assertEqual(error, "")
        self.assertEqual(referral.referrer, self.referrer)
        other = Referrer.objects.create(user=make_user("third"), upi_id="x@ybl")
        again, _ = attach_referral(self.saloon, other.code)
        self.assertIsNone(again)
        self.assertEqual(Referral.objects.get().referrer, self.referrer)

        own_saloon = Saloon.objects.create(owner=self.ref_user, name="Arun Cuts", whatsapp_number="+919822222222")
        none, error = attach_referral(own_saloon, self.referrer.code)
        self.assertIsNone(none)
        self.assertIn("own referral code", error)

    def test_approved_salon_cannot_be_referred(self):
        self.saloon.approval_status = Saloon.APPROVAL_APPROVED
        self.saloon.save()
        referral, _ = attach_referral(self.saloon, self.referrer.code)
        self.assertIsNone(referral)

    def test_progress_labels(self):
        referral, _ = attach_referral(self.saloon, self.referrer.code)
        self.assertIn("waiting for approval", progress(referral)["label"])
        self.saloon.approval_status = Saloon.APPROVAL_APPROVED
        self.saloon.save()
        self.assertIn("1–2 days after their first payment", progress(referral)["label"])


class RewardDueTests(TestCase):
    def setUp(self):
        self.referrer = Referrer.objects.create(user=make_user("arun"), upi_id="arun@okaxis")
        owner = make_user("owner")
        self.saloon = Saloon.objects.create(owner=owner, name="Glow Studio", whatsapp_number="+919811111111",
                                            is_whatsapp_verified=True, registration_step=5)
        self.referral, _ = attach_referral(self.saloon, self.referrer.code)
        self.saloon.approval_status = Saloon.APPROVAL_APPROVED
        self.saloon.is_active = True
        self.saloon.save()
        self.subscription, self.plan = assign_subscription_trial_on_approval(self.saloon)

    def _pay(self, amount, status=SubscriptionPaymentHistory.STATUS_SUCCESS, pid="pay_1"):
        return SubscriptionPaymentHistory.objects.create(
            subscription=self.subscription, saloon=self.saloon, plan=self.plan,
            amount=Decimal(amount), payment_status=status, razorpay_payment_id=pid,
        )

    def test_auth_charge_and_failed_payment_do_not_count(self):
        self._pay("5.00", pid="pay_auth")
        self._pay("499.00", status=SubscriptionPaymentHistory.STATUS_FAILED, pid="pay_fail")
        self.referral.refresh_from_db()
        self.assertEqual(self.referral.status, Referral.STATUS_REGISTERED)

    def test_first_full_payment_makes_reward_due_once(self):
        first = self._pay("499.00")
        self._pay("499.00", pid="pay_2")
        self.referral.refresh_from_db()
        self.assertEqual(self.referral.status, Referral.STATUS_DUE)
        self.assertEqual(self.referral.first_payment, first)
        self.assertEqual(self.referral.reward_amount, Decimal("199.00"))

    def test_test_salon_payment_does_not_count(self):
        self.saloon.is_test_saloon = True
        self.saloon.save()
        self._pay("699.00")
        self.referral.refresh_from_db()
        self.assertEqual(self.referral.status, Referral.STATUS_REGISTERED)

    def test_webhook_charge_marks_reward_due(self):
        os.environ["RAZORPAY_WEBHOOK_SECRET"] = "ref-secret"
        now = timezone.now()
        self.subscription.razorpay_subscription_id = "sub_ref"
        self.subscription.status = SaloonSubscription.STATUS_ACTIVE
        self.subscription.trial_ends_at = now - timedelta(days=1)
        self.subscription.save()
        body = json.dumps({"event": "subscription.charged", "payload": {
            "subscription": {"entity": {"id": "sub_ref", "status": "active",
                                        "current_start": int(now.timestamp()),
                                        "current_end": int((now + timedelta(days=30)).timestamp())}},
            "payment": {"entity": {"id": "pay_web", "amount": 49900, "currency": "INR", "method": "upi"}},
        }}).encode()
        sig = hmac.new(b"ref-secret", body, hashlib.sha256).hexdigest()
        response = Client().post(reverse("razorpay_subscription_webhook"), data=body,
                                 content_type="application/json", HTTP_X_RAZORPAY_SIGNATURE=sig)
        self.assertEqual(response.status_code, 200)
        self.referral.refresh_from_db()
        self.assertEqual(self.referral.status, Referral.STATUS_DUE)


class StaffReferralTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_superuser(username="boss", email="boss@example.com", password="pass12345")
        self.referrer = Referrer.objects.create(user=make_user("arun"), upi_id="arun@okaxis")
        saloon = Saloon.objects.create(owner=make_user("owner"), name="Glow Studio", whatsapp_number="+919811111111")
        self.referral = Referral.objects.create(referrer=self.referrer, saloon=saloon, code_used=self.referrer.code,
                                                status=Referral.STATUS_DUE, reward_due_at=timezone.now())
        self.client.login(username="boss", password="pass12345")

    def test_page_shows_full_payout_details_to_super_admin(self):
        response = self.client.get(reverse("staffpanel:referrals"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "arun@okaxis")
        self.assertContains(response, "Glow Studio")

    def test_normal_staff_cannot_open(self):
        staff = User.objects.create_user(username="helper", email="h@example.com", password="pass12345", is_staff=True)
        from staffpanel.models import StaffProfile
        StaffProfile.objects.create(user=staff, role=StaffProfile.ROLE_STAFF, status=StaffProfile.STATUS_ACTIVE)
        c = Client()
        c.login(username="helper", password="pass12345")
        response = c.get(reverse("staffpanel:referrals"))
        self.assertEqual(response.status_code, 302)

    def test_mark_paid_needs_utr_and_records_it(self):
        url = reverse("staffpanel:referral_mark_paid", args=[self.referral.id])
        self.client.post(url, {"payout_reference": ""})
        self.referral.refresh_from_db()
        self.assertEqual(self.referral.status, Referral.STATUS_DUE)

        self.client.post(url, {"payout_reference": "UTR123456"})
        self.referral.refresh_from_db()
        self.assertEqual(self.referral.status, Referral.STATUS_PAID)
        self.assertEqual(self.referral.payout_reference, "UTR123456")
        self.assertIn("arun@okaxis", self.referral.paid_to)
        self.assertEqual(self.referral.paid_by, self.admin)


class PublicPagesTests(TestCase):
    def test_terms_and_privacy_mention_refer_and_earn(self):
        terms = self.client.get(reverse("public_terms_and_conditions"))
        self.assertContains(terms, 'id="refer-earn"')
        self.assertContains(terms, "₹199")
        privacy = self.client.get(reverse("public_privacy_policy"))
        self.assertContains(privacy, "Refer &amp; Earn payout details")

    def test_home_page_promotes_refer_and_earn(self):
        response = self.client.get(reverse("landing_home"))
        self.assertContains(response, 'id="refer"')
        self.assertContains(response, reverse("refer_home"))
