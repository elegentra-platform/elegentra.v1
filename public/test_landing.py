from django.test import TestCase


class LandingRoutesTests(TestCase):
    """elegentra.com/ is the brand page; the browsing app lives at /explore/."""

    def test_home_is_the_brand_page_and_links_to_explore(self):
        response = self.client.get("/")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'href="/explore/"')
        self.assertNotContains(response, "noindex")

    def test_browsing_app_and_partner_page(self):
        self.assertEqual(self.client.get("/explore/").status_code, 200)
        self.assertEqual(self.client.get("/partner/").status_code, 200)

    def test_old_landing_site_addresses_redirect(self):
        expected = {
            "/pricing.html": "/partner/#pricing",
            "/saloons/partner/pricing/": "/partner/#pricing",
            "/partners.html": "/partner/",
            "/partner-with-us/": "/partner/",
            "/contact.html": "/contact-support/",
            "/privacy.html": "/privacy-policy/",
            "/terms.html": "/terms-and-conditions/",
            "/terms": "/terms-and-conditions/",
            "/privacy": "/privacy-policy/",
            "/contact": "/contact-support/",
            "/pricing": "/partner/#pricing",
            "/partners": "/partner/",
            "/pricing/": "/partner/#pricing",
            "/index.html": "/",
            "/brand/index.html": "/",
            "/welcome/": "/",
        }
        for old, new in expected.items():
            response = self.client.get(old)
            self.assertEqual(response.status_code, 301, old)
            self.assertEqual(response["Location"], new, old)

    def test_salon_subdomain_root_shows_the_salon_not_the_brand_page(self):
        from unittest import mock

        from django.http import HttpResponse

        with mock.patch("saloons.views.public_saloon", return_value=HttpResponse("salon page")) as view:
            response = self.client.get("/", HTTP_HOST="glowsalon.elegentra.com")
        self.assertEqual(response.content, b"salon page")
        self.assertEqual(view.call_args.args[1], "glowsalon")

        www = self.client.get("/", HTTP_HOST="www.elegentra.com")
        self.assertContains(www, 'href="/explore/"')

    def test_missing_page_shows_the_branded_404(self):
        from django.test import override_settings

        plain_static = {
            "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
            "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
        }
        with override_settings(DEBUG=False, STORAGES=plain_static):
            response = self.client.get("/no-such-page/")
        self.assertEqual(response.status_code, 404)
        self.assertContains(response, "salon map", status_code=404)
        self.assertContains(response, "noindex", status_code=404)

    def test_sitemap_lists_the_new_pages(self):
        body = self.client.get("/sitemap.xml").content.decode()
        self.assertIn("https://elegentra.com/partner/", body.replace("http://testserver", "https://elegentra.com"))
        self.assertNotIn("/partner-with-us/", body)
        self.assertIn("/explore/", body)
