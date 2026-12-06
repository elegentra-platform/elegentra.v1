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
    "contact.html": "public_contact_support",
    "privacy.html": "public_privacy_policy",
    "terms.html": "public_terms_and_conditions",
}
# Short addresses Google indexed from the old site (with and without the slash).
for _short, _name in {
    "partners": "landing_partner",
    "contact": "public_contact_support",
    "privacy": "public_privacy_policy",
    "terms": "public_terms_and_conditions",
}.items():
    _old_site[_short] = _name
    _old_site[_short + "/"] = _name

urlpatterns = [
    path("", landing_views.landing_home, name="landing_home"),
    path("partner/", landing_views.landing_partner, name="landing_partner"),
    path("partner-with-us/", RedirectView.as_view(pattern_name="landing_partner", permanent=True)),
    path("welcome/", RedirectView.as_view(pattern_name="landing_home", permanent=True)),
] + [
    path(old, RedirectView.as_view(pattern_name=name, permanent=True)) for old, name in _old_site.items()
] + [
    path(old, RedirectView.as_view(url="/partner/#pricing", permanent=True))
    for old in ("pricing.html", "pricing", "pricing/")
]
