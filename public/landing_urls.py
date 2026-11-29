from django.urls import path

from . import landing_views

# Preview addresses for the new brand pages. The current home ("/") and the
# current partner page ("/saloons/partner/") are not affected.
urlpatterns = [
    path("welcome/", landing_views.landing_home, name="landing_home"),
    path("partner-with-us/", landing_views.landing_partner, name="landing_partner"),
]
