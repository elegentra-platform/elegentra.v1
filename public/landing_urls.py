from django.urls import path
from django.views.generic import RedirectView

from . import landing_views

# elegentra.com/ is the brand page; the browsing app lives at /explore/.
# The old GitHub Pages landing site's addresses redirect to their new homes
# (Razorpay, Google and old links must never hit "page not found").
_old_site = {
    "index.html": "landing_home",
    "features.html": "landing_home",
    "brand/": "landing_home",
    "brand/index.html": "landing_home",
    "partners.html": "landing_partner",
    "pricing.html": "partner_pricing",
    "contact.html": "public_contact_support",
    "privacy.html": "public_privacy_policy",
    "terms.html": "public_terms_and_conditions",
}

urlpatterns = [
    path("", landing_views.landing_home, name="landing_home"),
    path("partner/", landing_views.landing_partner, name="landing_partner"),
    path("partner-with-us/", RedirectView.as_view(pattern_name="landing_partner", permanent=True)),
    path("welcome/", RedirectView.as_view(pattern_name="landing_home", permanent=True)),
] + [
    path(old, RedirectView.as_view(pattern_name=name, permanent=True)) for old, name in _old_site.items()
]
