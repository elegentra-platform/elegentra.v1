import json
from datetime import timedelta
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from core import indexnow
from core.seo import salon_schema_type
from plans.billing import get_default_subscription_plan
from plans.models import SaloonSubscription
from saloons.models import District, Saloon, SaloonProfile, State
from services.models import MainCategory, Service

User = get_user_model()


def _json_ld_blocks(html):
    blocks = []
    for chunk in html.split('<script type="application/ld+json">')[1:]:
        data = json.loads(chunk.split("</script>", 1)[0])
        blocks.extend(data if isinstance(data, list) else [data])
    return blocks


class SchemaTypeTests(TestCase):
    def test_picks_most_specific_type(self):
        self.assertEqual(salon_schema_type(["Haircut & Styling", "Hair coloring", "Threading"]), "HairSalon")
        self.assertEqual(salon_schema_type(["Spa & Massage"]), "DaySpa")
        self.assertEqual(salon_schema_type(["Nails & Beauty"]), "NailSalon")
        self.assertEqual(salon_schema_type(["Bridal and Makeup", "Threading"]), "BeautySalon")
        self.assertEqual(salon_schema_type([]), "BeautySalon")


class SalonPageSeoTests(TestCase):
    def setUp(self):
        owner = User.objects.create_user(username="owner", email="o@example.com", password="pass12345")
        state, _ = State.objects.get_or_create(name="Kerala")
        district, _ = District.objects.get_or_create(state=state, name="Ernakulam")
        self.saloon = Saloon.objects.create(
            owner=owner, name="Glow Salon", slug="glow-salon", whatsapp_number="+919888888888",
            is_whatsapp_verified=True, registration_step=5, approval_status=Saloon.APPROVAL_APPROVED,
        )
        SaloonProfile.objects.create(
            saloon=self.saloon, saloon_name="Glow Salon", owner_full_name="Owner", contact_number="+919888888888",
            category="unisex", state=state, district=district, city="Kochi", locality="MG Road",
        )
        SaloonSubscription.objects.create(
            saloon=self.saloon, plan=get_default_subscription_plan(), trial_ends_at=timezone.now() + timedelta(days=14)
        )
        hair, _ = MainCategory.objects.get_or_create(slug="haircut-styling", defaults={"name": "Haircut & Styling"})
        Service.objects.create(
            saloon=self.saloon, main_category=hair,
            name="Haircut", price="250.00", image="services/images/test.jpg", is_active=True,
        )

    def test_salon_page_has_specific_type_and_breadcrumbs(self):
        response = self.client.get(reverse("public_saloon", kwargs={"slug": self.saloon.slug}))
        self.assertEqual(response.status_code, 200)
        blocks = _json_ld_blocks(response.content.decode())
        types = [b["@type"] for b in blocks]
        self.assertIn("HairSalon", types)
        crumbs = next(b for b in blocks if b["@type"] == "BreadcrumbList")["itemListElement"]
        self.assertEqual([c["name"] for c in crumbs], ["Elegentra", "Ernakulam", "Kochi", "MG Road", "Glow Salon"])
        self.assertEqual([c["position"] for c in crumbs], [1, 2, 3, 4, 5])

    def test_llms_txt_describes_platform_and_lists_areas(self):
        response = self.client.get("/llms.txt")
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response["Content-Type"].startswith("text/plain"))
        text = response.content.decode()
        self.assertTrue(text.startswith("# Elegentra"))
        self.assertIn("verified", text.lower())
        self.assertIn("Salons in Ernakulam", text)
        self.assertIn("Approved salons listed right now: 1", text)


class BrandPagesSeoTests(TestCase):
    def test_home_and_partner_have_share_image_and_brand_schema(self):
        for name in ("landing_home", "landing_partner"):
            html = self.client.get(reverse(name)).content.decode()
            self.assertIn('property="og:image"', html)
            self.assertIn("og-elegentra", html)
            types = [b["@type"] for b in _json_ld_blocks(html)]
            self.assertIn("Organization", types)
            self.assertIn("WebSite", types)


@override_settings(SITE_URL="https://elegentra.com", INDEXNOW_KEY="0123456789abcdef0123456789abcdef")
class IndexNowTests(TestCase):
    def test_key_file_served_only_for_our_key(self):
        self.assertEqual(self.client.get("/0123456789abcdef0123456789abcdef.txt").content.decode(),
                         "0123456789abcdef0123456789abcdef")
        self.assertEqual(self.client.get("/ffffffffffffffffffffffffffffffff.txt").status_code, 404)

    def test_disabled_during_tests_and_filters_foreign_urls(self):
        with patch.object(indexnow, "_post") as post:
            self.assertEqual(indexnow.submit_urls(["https://elegentra.com/explore/"]), 0)
            post.assert_not_called()
        with patch.object(indexnow, "_enabled", return_value=True), patch.object(indexnow, "_post") as post:
            sent = indexnow.submit_urls(["https://elegentra.com/a/", "https://evil.example/x", "https://elegentra.com/a/"], wait=True)
            self.assertEqual(sent, 1)
            post.assert_called_once_with(["https://elegentra.com/a/"])


class StaffSeoCheckTests(TestCase):
    def test_super_admin_sees_seo_page(self):
        User.objects.create_superuser(username="boss", email="b@example.com", password="pass12345")
        self.client.login(username="boss", password="pass12345")
        response = self.client.get(reverse("staffpanel:seo_check"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "SEO Check")
        self.assertContains(response, "llms.txt")
