"""
New brand landing page and "Partner with us" page (preview).

Separate from the current home page (public.views.home) and the current
partner page (saloons.views.partner_home); neither is changed.
"""
import json

from django.shortcuts import render
from django.urls import reverse

from plans.billing import (
    FOUNDER_MONTHLY_AMOUNT,
    FOUNDER_PARTNER_LIMIT,
    FOUNDER_TRIAL_DAYS,
    STANDARD_MONTHLY_AMOUNT,
    STANDARD_TRIAL_DAYS,
)
from core.seo import og_image_url, organization_ld, website_ld
from plans.models import SaloonSubscription
from services.models import MainCategory


def _categories():
    """The app's real categories with their gold icons; each opens that category's results."""
    search_url = reverse("public_search")
    return [
        {"name": c.name, "icon": c.icon_image.url, "url": f"{search_url}?category={c.slug}"}
        for c in MainCategory.objects.filter(is_active=True).exclude(icon_image="").order_by("display_order", "name")
        if c.icon_image
    ]


def _founder_context():
    joined = SaloonSubscription.objects.filter(
        is_founder_partner=True, saloon__is_test_saloon=False
    ).count()
    joined = min(joined, FOUNDER_PARTNER_LIMIT)
    return {
        "founder_joined": joined,
        "founder_limit": FOUNDER_PARTNER_LIMIT,
        "founder_left": FOUNDER_PARTNER_LIMIT - joined,
        "founder_percent": round(joined * 100 / FOUNDER_PARTNER_LIMIT) if FOUNDER_PARTNER_LIMIT else 0,
        "founder_price": int(FOUNDER_MONTHLY_AMOUNT),
        "founder_trial_days": FOUNDER_TRIAL_DAYS,
        "standard_price": int(STANDARD_MONTHLY_AMOUNT),
        "standard_trial_days": STANDARD_TRIAL_DAYS,
    }


def _common_context():
    return {
        "browse_url": reverse("public_home"),
        "new_partner_url": reverse("landing_partner"),
        "landing_url": reverse("landing_home"),
        "register_url": f"{reverse('account_login')}?next={reverse('partner_home')}",
        "pricing_url": reverse("landing_partner") + "#pricing",
        "faq_url": reverse("public_faq"),
        "privacy_url": reverse("public_privacy_policy"),
        "terms_url": reverse("public_terms_and_conditions"),
        "refund_url": reverse("public_cancellation_refund_policy"),
        "contact_url": reverse("public_contact_support"),
        "login_url": reverse("account_login"),
        "refer_url": reverse("refer_home"),
    }


CUSTOMER_FAQS = [
    ("What is Elegentra?",
     "Elegentra is a beauty and wellness discovery platform. It helps you find trusted salons, spas, barber shops, "
     "nail studios and beauty professionals near you, compare their photos, services, prices and reviews, and "
     "contact them directly."),
    ("Is Elegentra free for customers?",
     "Yes. Browsing salons, saving your favourites and contacting a salon are completely free."),
    ("How do I book an appointment?",
     "Open a salon's profile and tap Chat on WhatsApp or Call to talk to the salon directly. Elegentra does not "
     "take bookings or payments for salon services."),
    ("Are the salons on Elegentra verified?",
     "Every salon is reviewed by the Elegentra team before it appears on the platform, so you see real businesses "
     "with real photos and services."),
    ("Do I need an account?",
     "No account is needed to browse. Log in with Google when you want to save salons or write a review."),
    ("I own a salon. How can I join?",
     "Open the Founder Partner page from the footer. Most salons finish signing up in about ten minutes."),
]


def _canonical(request, url_name):
    from saloons.utils import build_public_root_url

    return f"{build_public_root_url(request)}{reverse(url_name)}"


def _brand_seo(request):
    """Share image + Organization/WebSite structured data for the brand pages."""
    blocks = [organization_ld(request), website_ld(request, reverse("public_search"))]
    return {
        "og_image": og_image_url(request),
        "brand_json_ld": json.dumps(blocks, ensure_ascii=True),
    }


def landing_home(request):
    # A salon's own address (glowsalon.elegentra.com/) shows that salon, not the brand page.
    from saloons.utils import extract_saloon_slug_from_host

    host_slug = extract_saloon_slug_from_host(request)
    if host_slug:
        from saloons.views import public_saloon

        return public_saloon(request, host_slug)

    context ={**_common_context(), **_founder_context(), "faqs": CUSTOMER_FAQS, "categories": _categories(),
               "canonical_url": _canonical(request, "landing_home"), **_brand_seo(request)}
    return render(request, "landing/home.html", context)


def landing_partner(request):
    context = _common_context()
    founder = _founder_context()
    context.update(founder)
    context["categories"] = _categories()
    context["canonical_url"] = _canonical(request, "landing_partner")
    context.update(_brand_seo(request))
    context["checklist"] = [
        "Valid ID proof (Aadhaar or PAN)",
        "Salon front and inside photos",
        "Banner image for your salon profile",
        "Your top services with clear pricing",
        "Your active WhatsApp business number",
        "A Google account to sign in",
    ]
    context["faqs"] = [
        ("What do I need to register my salon?",
         "Keep your ID proof (Aadhaar or PAN), salon front and inside photos, a banner image, your main services "
         "with prices and your active WhatsApp number ready. You sign in with Google and confirm your WhatsApp "
         "number with an SMS code."),
        ("How much does Elegentra cost?",
         f"The first {founder['founder_limit']} approved salons get {founder['founder_trial_days']} days free, then "
         f"₹{founder['founder_price']}/month for life while their subscription stays active. After that, salons get "
         f"{founder['standard_trial_days']} days free, then ₹{founder['standard_price']}/month. You pay by UPI "
         "autopay or card."),
        ("Do you take a commission on my customers?",
         "No. Customers contact you directly on WhatsApp or by phone. Elegentra only charges the monthly "
         "subscription."),
        ("How long does approval take?",
         "Our team reviews every salon before it goes live. You can follow your approval status in your "
         "dashboard."),
        ("Can I cancel anytime?",
         "Yes. You can cancel autopay from your dashboard at any time. Your listing stays active until the end of "
         "the period you've already paid for."),
        ("How do I get help?",
         "Email hello.elegentra@gmail.com or use the Contact page. We help every partner during onboarding."),
    ]
    return render(request, "landing/partner.html", context)
