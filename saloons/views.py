import json
import random
from datetime import timedelta
from urllib.parse import urlsplit

from django.conf import settings
from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required
from django.http import JsonResponse
from django.utils import timezone
from django.contrib import messages
from django.urls import reverse
from django.db.models import Exists, OuterRef
from django.views.decorators.http import require_POST

from core.seo import breadcrumb_ld, build_absolute_url, build_image_url, build_seo_payload, json_ld_list, salon_schema_type, truncate_text
from .firebase_auth import FirebaseVerificationError, firebase_phone_auth_enabled, verify_phone_id_token
from core.image_processing import optimize_public_image_upload
from public.models import FavoriteSaloon
from plans.models import SaloonSubscription
from plans.billing import (
    FOUNDER_MONTHLY_AMOUNT,
    FOUNDER_PARTNER_LIMIT,
    FOUNDER_TRIAL_DAYS,
    STANDARD_MONTHLY_AMOUNT,
    STANDARD_TRIAL_DAYS,
    founder_spots_left,
    live_subscription_q,
)
from .serializers import (
    SaloonOnboardingStepOneSerializer,
    SaloonOnboardingStepTwoSerializer,
    
)
from .models import (
    Saloon,
    State,
    District,
    TrustedDevice,
    SaloonProfile,
    GalleryPost,
    SaloonReview,
    SaloonProfileView,
    SaloonMapClick,
    SaloonContactClick,
    GalleryView,
)
from services.models import Service, ServiceCategory, ServiceInterest
from services.category_choices import category_choice_context, category_choice_value, resolve_category_choice
from .utils import (
    build_saloon_public_url,
    build_service_slots,
    format_whatsapp_number,
    send_otp_whatsapp,
    generate_otp,
    mask_email,
    send_salon_verification_code,
    sync_saloon_slug_from_name,
)
from django.utils.text import slugify
from django.db.models import Q, Avg, Count
from referrals.models import Referral
from .review_aspects import ASPECT_KEYS, ASPECTS, SCORE_LABELS, percent as review_percent
from referrals.services import (
    SESSION_KEY as REFERRAL_SESSION_KEY,
    attach_referral,
    can_attach as can_attach_referral,
    find_referrer,
    normalize_code as normalize_referral_code,
    pending_code as pending_referral_code,
)


OTP_COOLDOWN_SECONDS = 5
OTP_MAX_ATTEMPTS = 3
OTP_LOCK_SECONDS = 5
User = get_user_model()

PROFILE_VIEW_HOURS = 12
SERVICE_INTEREST_HOURS = 12


def _is_salon_owner(request, saloon):
    return bool(request.user.is_authenticated and saloon.owner_id == request.user.id)


def _session_timestamp(request, key):
    raw = request.session.get(key)
    if not raw:
        return None
    try:
        return timezone.datetime.fromisoformat(raw)
    except (TypeError, ValueError):
        return None


def _mark_session_timestamp(request, key):
    request.session[key] = timezone.now().isoformat()
    request.session.modified = True


DAY_KEYS = [
    "monday",
    "tuesday",
    "wednesday",
    "thursday",
    "friday",
    "saturday",
    "sunday",
]


def _location_master_data():
    states = list(
        State.objects.filter(is_active=True)
        .order_by("name")
        .prefetch_related("districts")
    )
    districts_by_state = {
        str(state.id): [
            {"id": district.id, "name": district.name}
            for district in state.districts.filter(is_active=True).order_by("name")
        ]
        for state in states
    }
    return states, districts_by_state


def _format_time_label(value):
    if not value:
        return ""
    return value.strftime("%I:%M %p").lstrip("0")



def _platform_visible_saloons(queryset):
    now = timezone.now()
    live_subscription = SaloonSubscription.objects.filter(saloon=OuterRef("pk")).filter(live_subscription_q(now))
    return queryset.annotate(has_platform_access=Exists(live_subscription)).filter(has_platform_access=True)

def _display_name(saloon, profile=None):
    profile = profile or getattr(saloon, "profile", None)
    if profile and profile.saloon_name:
        return profile.saloon_name
    if saloon.name:
        return saloon.name
    return "Salon"


def _clean_location_label(locality="", city=""):
    locality = (locality or "").strip()
    city = (city or "").strip()

    if locality and city:
        locality_parts = [part.strip() for part in locality.split(",") if part.strip()]
        normalized_city = city.casefold()
        locality_parts = [part for part in locality_parts if part.casefold() != normalized_city]
        locality = ", ".join(locality_parts)

        if locality and locality.casefold().endswith(normalized_city):
            trimmed = locality[: -len(city)].rstrip(" ,")
            if trimmed:
                locality = trimmed

    return ", ".join([part for part in [locality, city] if part]) or "Location coming soon"


def _clean_locality_name(locality="", city=""):
    locality = (locality or "").strip()
    city = (city or "").strip()

    if locality and city:
        locality_parts = [part.strip() for part in locality.split(",") if part.strip()]
        normalized_city = city.casefold()
        locality_parts = [part for part in locality_parts if part.casefold() != normalized_city]
        locality = ", ".join(locality_parts)

        if locality and locality.casefold().endswith(normalized_city):
            trimmed = locality[: -len(city)].rstrip(" ,")
            if trimmed:
                locality = trimmed

    return locality


def _city_place_url(district_name, city_name):
    district_name = (district_name or "").strip()
    city_name = (city_name or "").strip()
    if not city_name:
        return ""
    if not district_name:
        return reverse("public_place_city_legacy", kwargs={"city_slug": slugify(city_name)})
    return reverse(
        "public_place_city",
        kwargs={"district_slug": slugify(district_name), "city_slug": slugify(city_name)},
    )


def _district_place_url(district_name):
    district_name = (district_name or "").strip()
    if not district_name:
        return ""
    return reverse("public_place_district", kwargs={"district_slug": slugify(district_name)})


def _locality_place_url(district_name, city_name, locality_name):
    district_name = (district_name or "").strip()
    city_name = (city_name or "").strip()
    locality_name = (locality_name or "").strip()
    if not city_name or not locality_name:
        return ""
    if not district_name:
        return reverse(
            "public_place_locality_legacy",
            kwargs={"city_slug": slugify(city_name), "locality_slug": slugify(locality_name)},
        )
    return reverse(
        "public_place_locality",
        kwargs={
            "district_slug": slugify(district_name),
            "city_slug": slugify(city_name),
            "locality_slug": slugify(locality_name),
        },
    )


def _build_hours_summary(profile):
    if not profile or not profile.opening_time or not profile.closing_time:
        return {
            "label": "",
            "is_open": None,
            "open_time": "",
            "close_time": "",
        }

    now = timezone.localtime()
    day_key = now.strftime("%A").lower()
    operating_days = profile.operating_days or DAY_KEYS
    is_operating_today = day_key in operating_days
    open_time = profile.opening_time
    close_time = profile.closing_time
    current_time = now.time().replace(second=0, microsecond=0)
    is_open = is_operating_today and open_time <= current_time <= close_time

    if is_open:
        label = f"Open now · Closes {_format_time_label(close_time)}"
    elif is_operating_today:
        label = f"Closed now · Opens {_format_time_label(open_time)}"
    else:
        label = "Closed today"

    return {
        "label": label,
        "is_open": is_open,
        "open_time": _format_time_label(open_time),
        "close_time": _format_time_label(close_time),
    }


def _get_review_summary(saloon):
    summary = saloon.reviews.filter(is_visible=True).aggregate(
        average=Avg("rating"),
        total=Count("id"),
        **{f"{key}_avg": Avg(key) for key in ASPECT_KEYS},
        **{f"{key}_count": Count(key) for key in ASPECT_KEYS},
    )
    average = summary["average"] or 0
    total = summary["total"] or 0
    aspects = []
    for aspect in ASPECTS:
        pct = review_percent(summary[f"{aspect['key']}_avg"])
        aspects.append({**aspect, "percent": pct, "count": summary[f"{aspect['key']}_count"]})
    return {
        "average": round(float(average), 1) if total else 0,
        "percent": review_percent(average) if total else 0,
        "total": total,
        "aspects": aspects,
        "has_aspects": any(a["percent"] is not None for a in aspects),
    }


def _saloon_card_payload(saloon, request=None):
    saloon = sync_saloon_slug_from_name(saloon)
    profile = getattr(saloon, "profile", None)
    image_url = ""
    if saloon.banner_image:
        image_url = saloon.banner_image.url

    return {
        "name": _display_name(saloon, profile),
        "slug": saloon.slug,
        "public_url": build_saloon_public_url(saloon.slug, request=request),
        "image": image_url or f"{settings.STATIC_URL}services/images/hero.webp",
        "location": _clean_location_label(
            profile.locality if profile else "",
            profile.city if profile else "",
        ).replace("Location coming soon", "Nearby"),
        "rating": getattr(saloon, "avg_rating", None),
        "review_count": getattr(saloon, "review_count", 0) or 0,
    }


def _related_saloons(saloon, profile, request=None):
    if not profile:
        return {"nearby": [], "city": []}

    base_queryset = (
        _platform_visible_saloons(Saloon.objects.filter(
            is_active=True,
            approval_status=Saloon.APPROVAL_APPROVED,
        ))
        .exclude(id=saloon.id)
        .annotate(avg_rating=Avg("reviews__rating", filter=Q(reviews__is_visible=True)))
        .annotate(review_count=Count("reviews", filter=Q(reviews__is_visible=True)))
        .select_related("profile")
        .prefetch_related("services")
    )

    nearby_queryset = base_queryset.none()
    if profile.locality and profile.city:
        nearby_queryset = base_queryset.filter(
            profile__city__iexact=profile.city,
            profile__locality__iexact=profile.locality,
        )

    city_queryset = base_queryset.none()
    if profile.city:
        city_queryset = base_queryset.filter(profile__city__iexact=profile.city)
        if profile.locality:
            city_queryset = city_queryset.exclude(profile__locality__iexact=profile.locality)

    return {
        "nearby": [_saloon_card_payload(item, request=request) for item in nearby_queryset.order_by("-updated_at", "-id")[:4]],
        "city": [_saloon_card_payload(item, request=request) for item in city_queryset.order_by("-updated_at", "-id")[:4]],
    }


def _saloon_json_ld(request, saloon, profile, display_name, map_url, review_summary, services):
    locality = profile.locality if profile else ""
    city = profile.city if profile else ""
    address = {
        "@type": "PostalAddress",
        "addressLocality": city,
        "streetAddress": locality,
        "addressCountry": "IN",
    }

    category_names = []
    for service in services:
        main = service.main_category if service.main_category_id else None
        if main is None and service.category_id and service.category.main_category_id:
            main = service.category.main_category
        category_names.append(main.name if main else (service.category.name if service.category_id else service.name))
    data = {
        "@context": "https://schema.org",
        "@type": salon_schema_type(category_names),
        "name": display_name,
        "url": build_absolute_url(request, reverse("public_saloon", kwargs={"slug": saloon.slug})),
        "description": truncate_text(profile.about if profile else ""),
        "telephone": saloon.whatsapp_number,
        "address": address,
        "areaServed": city or locality,
        "image": build_image_url(
            request,
            saloon.banner_image.url if saloon.banner_image else "",
        ),
    }

    if map_url:
        data["hasMap"] = map_url
    if profile and profile.latitude is not None and profile.longitude is not None:
        data["geo"] = {
            "@type": "GeoCoordinates",
            "latitude": float(profile.latitude),
            "longitude": float(profile.longitude),
        }
    if profile and profile.opening_time and profile.closing_time:
        days = profile.operating_days or DAY_KEYS
        schema_days = [f"https://schema.org/{day.capitalize()}" for day in days]
        data["openingHoursSpecification"] = [
            {
                "@type": "OpeningHoursSpecification",
                "dayOfWeek": schema_days,
                "opens": profile.opening_time.strftime("%H:%M"),
                "closes": profile.closing_time.strftime("%H:%M"),
            }
        ]
    if review_summary["total"]:
        data["aggregateRating"] = {
            "@type": "AggregateRating",
            "ratingValue": review_summary["average"],
            "reviewCount": review_summary["total"],
        }
    if services:
        data["makesOffer"] = [
            {
                "@type": "Offer",
                "itemOffered": {
                    "@type": "Service",
                    "name": service.name,
                },
                "priceCurrency": "INR",
                "price": str(service.offer_price or service.price),
            }
            for service in services[:8]
        ]
    return data


def _saloon_seo(request, saloon, profile, display_name, review_summary, services, map_url):
    city = profile.city if profile and profile.city else "your city"
    locality = profile.locality if profile and profile.locality else ""
    service_names = ", ".join(service.name for service in services[:3])
    location_label = ", ".join([part for part in [locality, city] if part])
    description_parts = [
        f"Discover {display_name}",
        f"in {location_label}" if location_label else "",
        f"with services like {service_names}" if service_names else "",
    ]
    description = " ".join(part for part in description_parts if part).strip()
    if review_summary["total"]:
        description += f". Rated {review_summary['average']} from {review_summary['total']} reviews."
    else:
        description += ". Explore services, timings, map location, and contact details."

    return build_seo_payload(
        request,
        title=f"{display_name} in {city} | Elegentra",
        description=description,
        canonical_url=build_absolute_url(request, reverse("public_saloon", kwargs={"slug": saloon.slug})),
        image_url=saloon.banner_image.url if saloon.banner_image else "",
        og_type="business.business",
        json_ld=json_ld_list(
            _saloon_json_ld(request, saloon, profile, display_name, map_url, review_summary, services),
            _saloon_breadcrumbs(request, saloon, profile, display_name),
        ),
    )


def _saloon_breadcrumbs(request, saloon, profile, display_name):
    """Elegentra › District › City › Area › Salon, so Google shows a readable trail instead of the URL."""
    from public.views import _city_place_url, _district_place_url, _locality_place_url

    district = profile.district.name if profile and profile.district_id else ""
    city = profile.city if profile else ""
    locality = profile.locality if profile else ""
    return breadcrumb_ld(request, [
        ("Elegentra", reverse("landing_home")),
        (district, _district_place_url(district)),
        (city, _city_place_url(district, city)),
        (locality, _locality_place_url(district, city, locality)),
        (display_name, reverse("public_saloon", kwargs={"slug": saloon.slug})),
    ])


REVIEW_TEXT_MAX = 500
AVATAR_COLORS = ["#d4889a", "#b48ad4", "#7aa5d8", "#6fb89a", "#d9a25f", "#c98b6b", "#8a9bd1"]

REVIEW_SORTS = {
    "recent": ("Most recent", ["-created_at", "-id"]),
    "highest": ("Highest rated", ["-rating", "-created_at"]),
    "lowest": ("Lowest rated", ["rating", "-created_at"]),
}
REVIEWS_PER_PAGE = 10


def _build_review_cards(reviews, current_user=None):
    usernames = [review.reviewer_name for review in reviews if review.reviewer_name]
    users = {
        user.username: user
        for user in User.objects.filter(username__in=usernames).prefetch_related("socialaccount_set")
    }

    cards = []
    for review in reviews:
        user = users.get(review.reviewer_name)
        avatar_url = ""
        display_name = review.reviewer_name

        if user:
            display_name = user.get_full_name().strip() or user.username
            social_account = user.socialaccount_set.first()
            if social_account:
                avatar_url = social_account.get_avatar_url()

        aspect_chips = [
            {**aspect, "score": getattr(review, aspect["key"]), "percent": review_percent(getattr(review, aspect["key"]))}
            for aspect in ASPECTS
            if getattr(review, aspect["key"], None)
        ]
        cards.append({
            "id": review.id,
            "display_name": display_name,
            "avatar_url": avatar_url,
            "avatar_color": AVATAR_COLORS[sum(map(ord, display_name or "?")) % len(AVATAR_COLORS)],
            "date_label": timezone.localtime(review.created_at).strftime("%b %d, %Y").replace(" 0", " "),
            "rating": review.rating,
            "stars": range(review.rating),
            "empty_stars": range(5 - review.rating),
            "aspects": aspect_chips,
            "review_text": review.review_text,
            "initial": (display_name[:1] or "?").upper(),
            "can_edit": bool(
                current_user
                and current_user.is_authenticated
                and review.reviewer_name == current_user.username
            ),
            "edited": bool(
                review.updated_at
                and review.created_at
                and review.updated_at > (review.created_at + timedelta(seconds=1))
            ),
        })

    return cards


def _gallery_posts_with_images(saloon):
    posts = list(saloon.gallery_posts.filter(is_hidden=False).select_related("service", "service__category").prefetch_related("media").all())
    return [post for post in posts if post.image_media]


def _gallery_media_items(saloon):
    items = []
    for post in _gallery_posts_with_images(saloon):
        for media in post.image_media:
            items.append({
                "url": media.file.url,
                "title": post.title or "",
                "description": post.description or "",
                "date_label": timezone.localtime(post.created_at).strftime("%b %d, %Y"),
            })
    return items


def build_service_slots(existing_services, rejection_map):
    """
    Always return exactly 3 slots for the UI
    """
    slots = []

    for i in range(3):
        if i < len(existing_services):
            service = existing_services[i]
            slots.append({
                "name": service["name"],
                "price": service["price"],
                "category_id": service.get("category_id"),
                "main_category_id": service.get("main_category_id"),
                "category_value": service.get("category_value", ""),
                "rejection": (
                    rejection_map.get(f"service_{i+1}")
                    or rejection_map.get(f"service_image_{i+1}")
                )
            })
        else:
            slots.append({
                "name": "",
                "price": "",
                "category_id": None,
                "main_category_id": None,
                "category_value": "",
                "rejection": None
            })

    return slots


def partner_home(request):
    if request.user.is_authenticated:
        saloon = Saloon.objects.filter(owner=request.user).first()

        if not saloon:
            return redirect("verify_whatsapp")

        if not saloon.is_whatsapp_verified:
            return redirect("verify_whatsapp")

        if saloon.registration_step <= 1:
            return redirect("saloon_onboarding_step_one")

        if saloon.registration_step == 2:
            return redirect("saloon_onboarding_step_two")

        if saloon.registration_step == 3:
            return redirect("saloon_onboarding_step_three")

        if saloon.registration_step == 4:
            return redirect("saloon_onboarding_step_four")

        return redirect("saloon_dashboard", username=request.user.username)

    checklist = [
        "Valid ID proof (Aadhaar or PAN)",
        "Salon front and inside photos",
        "Banner image for your salon profile",
        "Your top services with clear pricing",
        "Your active WhatsApp business number",
    ]

    faqs = [
        {
            "question": "How do I register my salon on Elegentra?",
            "answer": "Sign in, verify your WhatsApp number, and complete the onboarding steps with your salon details, verification photos, and service information.",
        },
        {
            "question": "What should I keep ready before starting?",
            "answer": "Keep your ID proof, salon front and inside photos, a good banner image, your service names with prices, and your active WhatsApp number ready for a faster signup.",
        },
        {
            "question": "Do I need to complete everything in one go?",
            "answer": "No. Elegentra saves your progress through the onboarding flow, so you can continue and finish your salon registration step by step.",
        },
        {
            "question": "Why does Elegentra ask for salon photos and documents?",
            "answer": "These help us verify businesses, improve trust, and make your salon profile look stronger for customers searching nearby beauty services.",
        },
        {
            "question": "Can I register my salon on Elegentra without visiting an office?",
            "answer": "Yes. Elegentra salon registration is fully online. You can complete the onboarding, upload verification items, and submit your business for approval directly from the partner page.",
        },
    ]

    seo = build_seo_payload(
        request,
        title="Elegentra Salon Registration | Register Your Salon, Spa, or Beauty Business",
        description=(
            "Register your salon on Elegentra with a premium partner profile, business verification, service setup, gallery setup, "
            "and customer-ready contact details for salon discovery."
        ),
        canonical_url=build_absolute_url(request, reverse("partner_home")),
    )

    return render(
        request,
        "saloons/partner_home.html",
        {
            "checklist": checklist,
            "partner_faqs": faqs,
            "seo": seo,
        },
    )


def partner_pricing(request):
    pricing_highlights = [
        "Personal premium salon website",
        "Visibility on Elegentra",
        "Google-friendly public pages",
        "Services, gallery, reviews, and WhatsApp lead flow",
    ]

    pricing_points = [
        {
            "title": "Premium website",
            "description": "Give your salon a clean, premium online presence that feels far beyond a basic listing.",
        },
        {
            "title": "Elegentra visibility",
            "description": "Be discoverable by nearby customers browsing salons, services, and local beauty businesses.",
        },
        {
            "title": "SEO-friendly profile",
            "description": "Your public pages are built to be easier for Google and local search traffic to understand.",
        },
        {
            "title": "Direct WhatsApp enquiries",
            "description": "Turn visitors into conversations with a simple lead flow that feels fast and familiar.",
        },
        {
            "title": "Brand trust signals",
            "description": "Show reviews, verified presentation, services, gallery posts, and salon details in one place.",
        },
        {
            "title": "Early partner access",
            "description": "Launch with introductory access reserved for a limited first group of partner salons.",
        },
    ]

    pricing_faqs = [
        {
            "question": "Is this a salon management software subscription?",
            "answer": "No. Elegentra pricing is for your premium salon website, online visibility, and discovery presence rather than payroll, billing, or internal management software.",
        },
        {
            "question": "What is included in the ₹999 plan?",
            "answer": "It includes your salon website experience on Elegentra, customer-facing service presentation, gallery and reviews, SEO-friendly public pages, and direct WhatsApp enquiry flow.",
        },
        {
            "question": "What does early partner access mean?",
            "answer": "It means selected salons can join during the introductory launch phase before standard rollout, while keeping the premium monthly plan positioning intact.",
        },
        {
            "question": "Do customers contact the salon directly?",
            "answer": "Yes. Elegentra is designed so interested visitors can move into direct WhatsApp conversation with the salon.",
        },
    ]

    pricing_path = "/saloons/partner/pricing/"

    seo = build_seo_payload(
        request,
        title="Elegentra Pricing | Premium Salon Website + Visibility",
        description=(
            "Explore Elegentra pricing for salons. Get a premium personal website, customer visibility, "
            "SEO-friendly salon pages, and direct WhatsApp enquiries."
        ),
        canonical_url=build_absolute_url(request, pricing_path),
    )

    return render(
        request,
        "saloons/partner_pricing.html",
        {
            "pricing_highlights": pricing_highlights,
            "pricing_points": pricing_points,
            "pricing_faqs": pricing_faqs,
            "seo": seo,
        },
    )


@login_required
def dashboard(request, username):
    if request.user.username != username:
        return redirect("public_home")

    saloon = Saloon.objects.filter(owner=request.user).first()
    if not saloon:
        return redirect("partner_home")

    if not saloon.is_whatsapp_verified:
        return redirect("verify_whatsapp")

    device_token = request.COOKIES.get("salon_device")
    if not device_token:
        return redirect("verify_whatsapp")

    trusted = TrustedDevice.objects.filter(
        user=request.user,
        device_token=device_token
    ).first()

    if not trusted:
        return redirect("verify_whatsapp")

    trusted.last_used_at = timezone.now()
    trusted.save(update_fields=["last_used_at"])

    # 🟡 SETUP IN PROGRESS — RESUME EXACT STEP
    if saloon.registration_step < 5:
        if saloon.registration_step == 1:
            continue_url = "saloon_onboarding_step_one"
        elif saloon.registration_step == 2:
            continue_url = "saloon_onboarding_step_two"
        elif saloon.registration_step == 3:
            continue_url = "saloon_onboarding_step_three"
        else:
            continue_url = "saloon_onboarding_step_four"

        return render(
            request,
            "saloons/dashboard/submitting.html",
            {
                "saloon": saloon,
                "continue_url": continue_url,
            }
        )

    # 🟠 PENDING ADMIN REVIEW
    if saloon.approval_status == Saloon.APPROVAL_PENDING:
        return render(
            request,
            "saloons/dashboard/pending.html",
            {"saloon": saloon}
        )

    # 🔴 REJECTED / INACTIVE
    if saloon.approval_status == Saloon.APPROVAL_REJECTED or not saloon.is_active:
        return render(
            request,
            "saloons/dashboard/rejected.html",
            {"saloon": saloon}
        )

    # 🟢 APPROVED & LIVE
    return render(
        request,
        "saloons/dashboard/dashboard.html",
        {"saloon": saloon}
    )



# ============================
# WHATSAPP VERIFICATION (UNCHANGED)
# ============================
@login_required
def verify_whatsapp(request):
    saloon = Saloon.objects.filter(owner=request.user).first()
    now = timezone.now()

    otp = request.session.get("vendor_otp")
    phone = request.session.get("vendor_phone")
    attempts = request.session.get("otp_attempts", 0)
    locked_until = request.session.get("otp_locked_until")
    current_phone = format_whatsapp_number(saloon.whatsapp_number) if saloon and saloon.whatsapp_number else ""
    is_existing_saloon = bool(saloon and current_phone)

    def render_verify(step):
        return render(
            request,
            "saloons/verify_whatsapp.html",
            {
                "step": step,
                "masked_phone": phone[-4:].rjust(len(phone), "*") if phone else "",
                "is_existing_saloon": is_existing_saloon,
                "saved_number_invalid": bool(saloon and saloon.whatsapp_number and not current_phone),
                "otp_channel": request.session.get("vendor_otp_channel", "whatsapp"),
                "masked_email": mask_email(request.user.email),
                "firebase_enabled": firebase_phone_auth_enabled(),
                "firebase_config": settings.FIREBASE_WEB_CONFIG,
                # The owner's own number, needed by the browser to request the SMS.
                "existing_phone": current_phone if is_existing_saloon else "",
            },
        )

    def deliver_code(code):
        """Send the code by WhatsApp, or by email when WhatsApp OTP isn't available."""
        channel = send_salon_verification_code(phone, code, request.user.email)
        request.session["vendor_otp_channel"] = channel
        return channel

    # Fresh partner flows should not inherit OTP session state from an older account/session.
    if not saloon and request.method == "GET":
        if otp or phone:
            for key in ["vendor_otp", "vendor_phone", "otp_attempts", "otp_locked_until"]:
                request.session.pop(key, None)
            otp = None
            phone = None

    # Existing salons must always verify against their already stored WhatsApp number.
    if is_existing_saloon:
        if phone != current_phone:
            request.session.pop("vendor_otp", None)
            request.session["vendor_phone"] = current_phone
            otp = None
        phone = current_phone

    if locked_until:
        unlock_time = timezone.datetime.fromisoformat(locked_until)
        if now < unlock_time:
            remaining = int((unlock_time - now).total_seconds())
            messages.error(request, f"Too many attempts. Try again in {remaining} seconds.")
            return render_verify("otp" if otp and phone else "phone")
        request.session.pop("otp_attempts", None)
        request.session.pop("otp_locked_until", None)
        attempts = 0

    use_firebase_sms = firebase_phone_auth_enabled()

    # With Firebase SMS, the owner taps "Send OTP" on the page; don't auto-send another code.
    if request.method == "GET" and is_existing_saloon and phone and not otp and not use_firebase_sms:
        if Saloon.objects.filter(
            whatsapp_number=phone,
            is_whatsapp_verified=True,
        ).exclude(owner=request.user).exists():
            messages.error(request, "This WhatsApp number is already linked to another salon.")
            return render_verify("phone")

        new_otp = generate_otp()
        request.session.update({
            "vendor_otp": str(new_otp),
            "vendor_phone": phone,
            "otp_attempts": 1,
        })
        otp = str(new_otp)
        try:
            deliver_code(new_otp)
        except Exception:
            messages.error(request, "We couldn't send the OTP right now. Please try again in a moment.")
            return render_verify("phone")
        return render_verify("otp")

    if request.method == "POST" and "send_otp" in request.POST:
        if is_existing_saloon:
            phone = current_phone
        else:
            raw_phone = request.POST.get("phone")
            phone = format_whatsapp_number(raw_phone) if raw_phone else request.session.get("vendor_phone")

        if not phone:
            messages.error(request, "Enter a valid mobile number (10 digits for India).")
            return render_verify("phone")

        if Saloon.objects.filter(
            whatsapp_number=phone,
            is_whatsapp_verified=True,
        ).exclude(owner=request.user).exists():
            messages.error(request, "This WhatsApp number is already linked to another salon.")
            return render_verify("phone")

        attempts += 1
        if attempts > OTP_MAX_ATTEMPTS:
            lock_until = now + timedelta(seconds=OTP_LOCK_SECONDS)
            request.session["otp_locked_until"] = lock_until.isoformat()
            messages.error(request, "OTP locked. Try again later.")
            return render_verify("phone")

        new_otp = generate_otp()
        request.session.update({
            "vendor_otp": str(new_otp),
            "vendor_phone": phone,
            "otp_attempts": attempts,
        })
        otp = str(new_otp)
        try:
            deliver_code(new_otp)
        except Exception:
            messages.error(request, "We couldn't send the OTP right now. Please try again in a moment.")
            return render_verify("phone")
        return render_verify("otp")

    if request.method == "POST" and "verify_otp" in request.POST:
        if is_existing_saloon:
            phone = current_phone

        if request.POST.get("otp") != otp:
            messages.error(request, "Invalid OTP")
            return render_verify("otp")

        if Saloon.objects.filter(
            whatsapp_number=phone,
            is_whatsapp_verified=True,
        ).exclude(owner=request.user).exists():
            messages.error(request, "This WhatsApp number is already verified by another salon.")
            return render_verify("phone")

        redirect_url, device_token = _complete_salon_verification(request, saloon, phone)
        redirect_to = redirect(redirect_url)
        _set_trusted_device_cookie(redirect_to, device_token)
        return redirect_to

    if otp and phone:
        return render_verify("otp")

    return render_verify("phone")


def _complete_salon_verification(request, saloon, phone):
    """Mark the number verified (creating the salon for new partners) and trust this device."""
    is_new_vendor = False
    if not saloon:
        saloon = Saloon.objects.create(
            owner=request.user,
            whatsapp_number=phone,
            is_whatsapp_verified=True,
            registration_step=1,
        )
        is_new_vendor = True
    else:
        saloon.is_whatsapp_verified = True
        update_fields = ["is_whatsapp_verified"]
        # A salon whose saved number was invalid (e.g. a typo) re-entered and
        # proved a correct one; valid saved numbers can't reach here changed,
        # because both verify paths require a match with the saved number.
        if format_whatsapp_number(saloon.whatsapp_number) != phone:
            saloon.whatsapp_number = phone
            update_fields.append("whatsapp_number")
        saloon.save(update_fields=update_fields)

    trusted = TrustedDevice.objects.create(user=request.user)

    for key in ["vendor_otp", "vendor_phone", "otp_attempts", "otp_locked_until", "vendor_otp_channel"]:
        request.session.pop(key, None)

    if is_new_vendor:
        redirect_url = reverse("saloon_onboarding_step_one")
    else:
        redirect_url = reverse("saloon_dashboard", kwargs={"username": request.user.username})
    return redirect_url, str(trusted.device_token)


def _set_trusted_device_cookie(response, device_token):
    response.set_cookie(
        "salon_device",
        device_token,
        max_age=60 * 60 * 24 * 60,
        httponly=True,
        samesite="Lax",
    )


@login_required
@require_POST
def verify_whatsapp_firebase(request):
    """
    Finish verification after Firebase sent the SMS code and the owner confirmed it.
    The page posts Firebase's ID token; we verify it with Google before trusting it.
    """
    if not firebase_phone_auth_enabled():
        return JsonResponse({"ok": False, "message": "SMS verification isn't available right now."}, status=400)

    try:
        payload = json.loads(request.body.decode("utf-8") or "{}")
    except (ValueError, UnicodeDecodeError):
        payload = {}

    try:
        verified_phone = verify_phone_id_token(payload.get("id_token", ""))
    except FirebaseVerificationError as exc:
        return JsonResponse({"ok": False, "message": str(exc)}, status=400)

    saloon = Saloon.objects.filter(owner=request.user).first()
    current_phone = format_whatsapp_number(saloon.whatsapp_number) if saloon and saloon.whatsapp_number else ""

    if current_phone and verified_phone != current_phone:
        return JsonResponse(
            {"ok": False, "message": "The verified number doesn't match your salon's WhatsApp number."},
            status=400,
        )

    if Saloon.objects.filter(
        whatsapp_number=verified_phone,
        is_whatsapp_verified=True,
    ).exclude(owner=request.user).exists():
        return JsonResponse({"ok": False, "message": "This number is already linked to another salon."}, status=400)

    redirect_url, device_token = _complete_salon_verification(request, saloon, verified_phone)
    response = JsonResponse({"ok": True, "redirect_url": redirect_url})
    _set_trusted_device_cookie(response, device_token)
    return response


@login_required
@require_POST
def resolve_map_location(request):
    raw_link = (request.POST.get("google_map_link") or "").strip()
    if not raw_link:
        return JsonResponse({"ok": False, "message": "Map link is required."}, status=400)

    expanded_link = SaloonProfile.expand_google_map_link(raw_link)
    coordinates = SaloonProfile.extract_coordinates_from_map_link(expanded_link)
    if not coordinates:
        return JsonResponse(
            {
                "ok": False,
                "expanded_link": expanded_link,
                "message": "We could not read coordinates from this map link.",
            },
            status=400,
        )

    latitude, longitude = coordinates
    return JsonResponse(
        {
            "ok": True,
            "expanded_link": expanded_link,
            "latitude": str(latitude),
            "longitude": str(longitude),
        }
    )


# ============================
# STEP 1 – NO ADMIN SUBMIT
# ============================
@login_required
def saloon_onboarding_step_one(request):
    saloon = Saloon.objects.filter(owner=request.user).first()
    whatsapp_verified = request.session.get("whatsapp_verified", False)
    states, districts_by_state = _location_master_data()

    # Allow proceeding if WhatsApp verified in session, even if Saloon object not created
    if not saloon and not whatsapp_verified:
        return redirect("verify_whatsapp")

    profile = getattr(saloon, "profile", None) if saloon else None

    context = {
        "data": {},
        "saloon_types": SaloonProfile.CATEGORY_CHOICES,
        "is_resubmission": False,
        "rejection_map": {},
        "states": states,
        "districts_by_state": districts_by_state,
    }

    existing_referral = Referral.objects.filter(saloon=saloon).first() if saloon else None
    context["referral_existing"] = existing_referral.code_used if existing_referral else ""
    context["referral_allowed"] = not existing_referral and (saloon is None or can_attach_referral(saloon))

    if request.method == "POST":
        serializer = SaloonOnboardingStepOneSerializer(data=request.POST)
        referral_code = normalize_referral_code(request.POST.get("referral_code"))
        referral_error = ""
        if context["referral_allowed"] and referral_code:
            referrer = find_referrer(referral_code)
            if referrer is None:
                referral_error = "That referral code isn't valid. Check it or leave the box empty."
            elif referrer.user_id == request.user.id:
                referral_error = "You can't use your own referral code."

        if serializer.is_valid() and not referral_error:
            # Save profile (creates Saloon if it doesn't exist)
            serializer.save(request.user)
            if context["referral_allowed"] and referral_code:
                saved_saloon = Saloon.objects.filter(owner=request.user).first()
                if saved_saloon:
                    attach_referral(saved_saloon, referral_code)
                    request.session.pop(REFERRAL_SESSION_KEY, None)

            # Update registration step if Saloon exists
            if saloon:
                saloon.registration_step = 2
                saloon.save(update_fields=["registration_step"])

            return redirect("saloon_onboarding_step_two")

        context["data"] = {
            "saloon_name": request.POST.get("saloon_name", ""),
            "saloon_type": request.POST.get("saloon_type", ""),
            "owner_full_name": request.POST.get("owner_full_name", ""),
            "contact_number": request.POST.get("contact_number", ""),
            "state_id": request.POST.get("state_id", ""),
            "district_id": request.POST.get("district_id", ""),
            "area_locality": request.POST.get("area_locality", ""),
            "city": request.POST.get("city", ""),
            "latitude": request.POST.get("latitude", ""),
            "longitude": request.POST.get("longitude", ""),
            "google_map_link": request.POST.get("google_map_link", ""),
            "opening_time": request.POST.get("opening_time", ""),
            "closing_time": request.POST.get("closing_time", ""),
            "operating_days": request.POST.getlist("operating_days"),
            "referral_code": referral_code,
        }
        normalized_errors = {}
        for field, error_list in serializer.errors.items():
            if isinstance(error_list, (list, tuple)) and error_list:
                normalized_errors[field] = str(error_list[0])
            else:
                normalized_errors[field] = str(error_list)

        if referral_error:
            normalized_errors["referral_code"] = referral_error
        context["rejection_map"] = normalized_errors
        context["is_resubmission"] = True

    else:
        context["data"] = {
            "saloon_name": saloon.name if saloon else "",
            "saloon_type": profile.category if profile else "",
            "owner_full_name": profile.owner_full_name if profile else "",
            "contact_number": profile.contact_number if profile else "",
            "state_id": str(profile.state_id) if profile and profile.state_id else (str(states[0].id) if len(states) == 1 else ""),
            "district_id": str(profile.district_id) if profile and profile.district_id else "",
            "area_locality": profile.locality if profile else "",
            "city": profile.city if profile else "",
            "latitude": profile.latitude if profile and profile.latitude is not None else "",
            "longitude": profile.longitude if profile and profile.longitude is not None else "",
            "google_map_link": profile.google_map_link if profile else "",
            "opening_time": profile.opening_time.strftime("%H:%M") if profile and profile.opening_time else "",
            "closing_time": profile.closing_time.strftime("%H:%M") if profile and profile.closing_time else "",
            "operating_days": profile.operating_days if profile and profile.operating_days else DAY_KEYS,
            "referral_code": pending_referral_code(request),
        }

    return render(request, "saloons/onboarding/onboarding_step_1.html", context)

# ============================
# STEP 2 – FINAL SUBMIT TO ADMIN
# ============================
@login_required
def saloon_onboarding_step_two(request):
    saloon = get_object_or_404(Saloon, owner=request.user)
    verification = getattr(saloon, "verification", None)

    # 🔴 normalize rejection reasons
    rejection_map = {}
    for r in saloon.rejection_reasons.all():
        if r.field_key.startswith("inside_image"):
            rejection_map["inside_images"] = r.message
        elif r.field_key.startswith("outside_image"):
            rejection_map["outside_images"] = r.message
        else:
            rejection_map[r.field_key] = r.message

    existing_images = {
        "owner_id_proof": verification.owner_id_proof.url if verification and verification.owner_id_proof else None,
        "inside_images": [],
        "outside_images": [],
        "owner_id_number": verification.owner_id_number if verification else "",
    }

    if verification:
        for i in range(1, 4):
            img = getattr(verification, f"inside_image_{i}", None)
            if img:
                existing_images["inside_images"].append(img.url)

        for i in range(1, 4):
            img = getattr(verification, f"outside_image_{i}", None)
            if img:
                existing_images["outside_images"].append(img.url)

    if request.method == "POST":
        serializer = SaloonOnboardingStepTwoSerializer(
            data=request.POST,
            context={
                "saloon": saloon,
                "request": request,
            },
        )

        if serializer.is_valid():
            serializer.save()

            saloon.rejection_reasons.all().delete()

            saloon.registration_step = 3
            saloon.save(update_fields=["registration_step"])

            return redirect("saloon_onboarding_step_three")


        normalized_errors = {}
        for field, error_list in serializer.errors.items():
            if isinstance(error_list, (list, tuple)) and error_list:
                normalized_errors[field] = str(error_list[0])
            else:
                normalized_errors[field] = str(error_list)

        rejection_map = {**rejection_map, **normalized_errors}
        existing_images["owner_id_number"] = request.POST.get("owner_id_number", "")

    return render(
        request,
        "saloons/onboarding/onboarding_step_2.html",
        {
            "rejection_map": rejection_map,
            "existing_images": existing_images,
        },
    )

# ============================
# STEP 3 – SERVICES (MAX 3)
# ============================
# ============================
# STEP 3 – SERVICES (MAX 3)
# ============================
@login_required
def saloon_onboarding_step_three(request):
    saloon = get_object_or_404(Saloon, owner=request.user)

    if saloon.registration_step < 3:
        return redirect("saloon_onboarding_step_two")

    rejection_map = {
        r.field_key: r.message
        for r in saloon.rejection_reasons.all()
    }

    main_categories, own_pending_categories = category_choice_context(saloon)

    existing_services_qs = Service.objects.filter(
        saloon=saloon,
        added_during_onboarding=True
    ).order_by("id")[:3]

    def normalize_services(qs):
        return [{
            "name": s.name,
            "price": s.price,
            "category_id": s.category_id,
            "main_category_id": s.main_category_id,
            "category_value": category_choice_value(s),
        } for s in qs]

    if request.method == "POST":
        banner = request.FILES.get("banner_image")
        services = []

        for i in range(1, 4):
            name = request.POST.get(f"service_name_{i}", "").strip()
            price = request.POST.get(f"service_price_{i}", "").strip()
            category_value = request.POST.get(f"service_category_{i}")
            new_category = request.POST.get(f"service_new_category_{i}", "").strip()

            if name or price or category_value or new_category:
                slot_errors = []
                if not name:
                    slot_errors.append("Service name is required.")
                if not price:
                    slot_errors.append("Price is required.")
                if not category_value and not new_category:
                    slot_errors.append("Category is required.")

                if slot_errors:
                    rejection_map[f"service_{i}"] = " ".join(slot_errors)
                    continue

                if new_category:
                    category, _ = ServiceCategory.objects.get_or_create(
                        name=new_category,
                        defaults={
                            "slug": slugify(new_category),
                            "is_active": True,
                            "is_approved": False,
                            "created_by_saloon": saloon,
                        }
                    )
                    main_category = None
                else:
                    category, main_category = resolve_category_choice(category_value, saloon)
                    if not category and not main_category:
                        rejection_map[f"service_{i}"] = "Please select an available category."
                        continue

                services.append({
                    "name": name,
                    "price": price,
                    "category_id": category.id if category else None,
                    "main_category_id": main_category.id if main_category else None,
                    "category_value": f"category:{category.id}" if category else f"main:{main_category.id}",
                })

        if not banner and not saloon.banner_image:
            rejection_map["banner_image"] = "Banner image is required"

        if not services:
            rejection_map["services"] = "At least one service is required"

        if rejection_map:
            service_slots = build_service_slots(services, rejection_map)
            return render(request, "saloons/onboarding/onboarding_step_3.html", {
                "service_slots": service_slots,
                "banner_image": saloon.banner_image.url if saloon.banner_image else None,
                "rejection_map": rejection_map,
                "main_categories": main_categories,
                "own_pending_categories": own_pending_categories,
            })

        # ===== SAVE =====
        if banner:
            saloon.banner_image = optimize_public_image_upload(banner)

        Service.objects.filter(
            saloon=saloon,
            added_during_onboarding=True
        ).delete()

        for s in services:
            Service.objects.create(
                saloon=saloon,
                name=s["name"],
                price=s["price"],
                category_id=s["category_id"],
                main_category_id=s["main_category_id"],
                is_active=False,
                is_visible=True,
                added_during_onboarding=True,
            )

        # 🔥 ONLY MOVE TO STEP 4
        saloon.registration_step = 4
        saloon.save()

        return redirect("saloon_onboarding_step_four")

    normalized_services = normalize_services(existing_services_qs)
    service_slots = build_service_slots(normalized_services, rejection_map)

    return render(request, "saloons/onboarding/onboarding_step_3.html", {
        "service_slots": service_slots,
        "banner_image": saloon.banner_image.url if saloon.banner_image else None,
        "rejection_map": rejection_map,
        "main_categories": main_categories,
        "own_pending_categories": own_pending_categories,
    })
@login_required
def saloon_onboarding_step_four(request):
    saloon = get_object_or_404(Saloon, owner=request.user)

    if saloon.registration_step < 4:
        return redirect("saloon_onboarding_step_three")

    if request.method == "POST":
        # 🔥 Directly submit to admin without checkbox
        saloon.approval_status = Saloon.APPROVAL_PENDING
        saloon.registration_step = 5  # onboarding completed
        saloon.rejection_reasons.all().delete()
        saloon.save()

        return redirect("saloon_dashboard", username=request.user.username)

    return render(request, "saloons/onboarding/onboarding_step_4.html", {
        "saloon": saloon,
        "founder_spots_left": founder_spots_left(),
        "founder_limit": FOUNDER_PARTNER_LIMIT,
        "founder_trial_days": FOUNDER_TRIAL_DAYS,
        "founder_price": FOUNDER_MONTHLY_AMOUNT,
        "standard_trial_days": STANDARD_TRIAL_DAYS,
        "standard_price": STANDARD_MONTHLY_AMOUNT,
    })


def public_saloon(request, slug):
    saloon = get_object_or_404(
        _platform_visible_saloons(Saloon.objects.filter(
            is_active=True,
            approval_status=Saloon.APPROVAL_APPROVED,
        )),
        slug=slug,
    )

    saloon = sync_saloon_slug_from_name(saloon)

    canonical_url = build_saloon_public_url(saloon.slug, request=request)
    canonical_parts = urlsplit(canonical_url)
    canonical_host = (canonical_parts.netloc or "").lower()
    canonical_path = canonical_parts.path or "/"
    request_host = (request.get_host() or "").lower()
    request_path = request.path or "/"
    if canonical_host and (request_host != canonical_host or request_path != canonical_path):
        return redirect(canonical_url)

    profile = getattr(saloon, "profile", None)
    if not _is_salon_owner(request, saloon):
        key = f"elegentra_profile_view:{saloon.pk}"
        previous = _session_timestamp(request, key)
        if not previous or timezone.now() - previous >= timedelta(hours=PROFILE_VIEW_HOURS):
            SaloonProfileView.objects.create(saloon=saloon)
            _mark_session_timestamp(request, key)
    map_url = profile.get_google_maps_url() if profile else ""
    services = saloon.services.filter(
        is_active=True,
        is_visible=True,
        is_deleted=False,
    ).select_related("category__main_category", "main_category")
    service_category_filters = []
    seen_category_keys = set()
    for service in services:
        key = f"category:{service.category_id}" if service.category_id else f"main:{service.main_category_id}"
        if key not in seen_category_keys:
            service_category_filters.append({"key": key, "name": service.category_label})
            seen_category_keys.add(key)
    display_name = _display_name(saloon, profile)
    whatsapp_template = profile.get_whatsapp_prefill_template() if profile else ""
    whatsapp_number = "".join(ch for ch in saloon.whatsapp_number if ch.isdigit())
    gallery_posts = _gallery_posts_with_images(saloon)
    gallery_items = _gallery_media_items(saloon)
    review_summary = _get_review_summary(saloon)
    review_sort = request.GET.get("rsort") if request.GET.get("rsort") in REVIEW_SORTS else "recent"
    try:
        review_limit = max(REVIEWS_PER_PAGE, min(int(request.GET.get("rshow", REVIEWS_PER_PAGE)), 500))
    except (TypeError, ValueError):
        review_limit = REVIEWS_PER_PAGE
    reviews = saloon.reviews.filter(is_visible=True).order_by(*REVIEW_SORTS[review_sort][1])[:review_limit]
    review_cards = _build_review_cards(reviews, request.user)
    my_review = (
        saloon.reviews.filter(is_visible=True, reviewer_name=request.user.username).first()
        if request.user.is_authenticated else None
    )
    hours_summary = _build_hours_summary(profile)
    related_saloons = _related_saloons(saloon, profile, request=request)
    district_name = profile.district.name if profile and profile.district else ""
    city_name = profile.city if profile and profile.city else ""
    locality_name = _clean_locality_name(
        profile.locality if profile else "",
        city_name,
    )
    location_label = ", ".join([part for part in [locality_name, city_name, district_name] if part]) or "Location coming soon"
    city_place_url = _city_place_url(district_name, city_name)
    is_favorited = bool(
        request.user.is_authenticated
        and FavoriteSaloon.objects.filter(user=request.user, saloon=saloon).exists()
    )
    return render(
        request,
        "saloons/public_saloon.html",
        {
            "saloon": saloon,
            "profile": profile,
            "display_name": display_name,
            "map_url": map_url,
            "services": services,
            "service_category_filters": service_category_filters,
            "whatsapp_template": whatsapp_template,
            "public_whatsapp_number": whatsapp_number,
            "gallery_posts": gallery_posts,
            "gallery_items": gallery_items,
            "gallery_image_total": len(gallery_items),
            "reviews": reviews,
            "review_cards": review_cards,
            "review_summary": review_summary,
            "review_sort": review_sort,
            "review_sorts": [(key, label) for key, (label, _) in REVIEW_SORTS.items()],
            "review_more_limit": review_limit + REVIEWS_PER_PAGE if review_summary["total"] > review_limit else 0,
            "my_review": my_review,
            "write_review_url": reverse("public_saloon_add_review", kwargs={"slug": saloon.slug}),
            "hours_summary": hours_summary,
            "location_label": location_label,
            "district_name": district_name,
            "city_name": city_name,
            "locality_name": locality_name,
            "city_place_url": city_place_url,
            "district_place_url": _district_place_url(district_name) if district_name else "",
            "public_profile_url": build_saloon_public_url(saloon.slug, request=request),
            "is_favorited": is_favorited,
            "related_nearby_saloons": related_saloons["nearby"],
            "related_city_saloons": related_saloons["city"],
            "seo": _saloon_seo(request, saloon, profile, display_name, review_summary, list(services), map_url),
            "public_has_saloon": bool(request.user.is_authenticated and Saloon.objects.filter(owner=request.user).exists()),
        },
    )


@login_required
@require_POST
def public_saloon_favorite_toggle(request, slug):
    saloon = get_object_or_404(
        Saloon,
        slug=slug,
        is_active=True,
        approval_status=Saloon.APPROVAL_APPROVED,
    )
    favorite, created = FavoriteSaloon.objects.get_or_create(user=request.user, saloon=saloon)
    if created:
        return JsonResponse({"ok": True, "is_favorited": True})

    favorite.delete()
    return JsonResponse({"ok": True, "is_favorited": False})


@require_POST
def public_saloon_map_click(request, slug):
    saloon = get_object_or_404(
        Saloon,
        slug=slug,
        is_active=True,
        approval_status=Saloon.APPROVAL_APPROVED,
    )
    if not _is_salon_owner(request, saloon):
        page_key = f"elegentra_page_action:{saloon.pk}:map"
        if not request.session.get(page_key):
            SaloonMapClick.objects.create(saloon=saloon)
            request.session[page_key] = True
            request.session.modified = True
    return JsonResponse({"ok": True})


@require_POST
def public_saloon_contact_click(request, slug, kind):
    saloon = get_object_or_404(Saloon, slug=slug, is_active=True, approval_status=Saloon.APPROVAL_APPROVED)
    if kind not in {SaloonContactClick.CALL, SaloonContactClick.WHATSAPP}:
        return JsonResponse({"ok": False}, status=400)
    if not _is_salon_owner(request, saloon):
        page_key = f"elegentra_page_action:{saloon.pk}:{kind}"
        if not request.session.get(page_key):
            SaloonContactClick.objects.create(saloon=saloon, kind=kind)
            request.session[page_key] = True
            request.session.modified = True
    return JsonResponse({"ok": True})


@require_POST
def public_saloon_page_resume(request, slug):
    saloon = get_object_or_404(Saloon, slug=slug, is_active=True, approval_status=Saloon.APPROVAL_APPROVED)
    for kind in ("map", SaloonContactClick.CALL, SaloonContactClick.WHATSAPP):
        request.session.pop(f"elegentra_page_action:{saloon.pk}:{kind}", None)
    request.session.modified = True
    return JsonResponse({"ok": True})


@require_POST
def public_service_interest_reset(request, slug):
    saloon = get_object_or_404(Saloon, slug=slug, is_active=True, approval_status=Saloon.APPROVAL_APPROVED)
    ids = [str(value).strip() for value in request.POST.getlist("service_id") if str(value).strip()]
    for service_id in ids:
        request.session.pop(f"elegentra_service_interest:{saloon.pk}:{service_id}", None)
    request.session.modified = True
    return JsonResponse({"ok": True})


@require_POST
def public_service_interest(request, slug):
    saloon = get_object_or_404(
        Saloon,
        slug=slug,
        is_active=True,
        approval_status=Saloon.APPROVAL_APPROVED,
    )
    service_id = (request.POST.get("service_id") or "").strip()
    service = get_object_or_404(
        Service,
        id=service_id,
        saloon=saloon,
        is_active=True,
        is_deleted=False,
    )
    if not _is_salon_owner(request, saloon):
        key = f"elegentra_service_interest:{saloon.pk}:{service.pk}"
        previous = _session_timestamp(request, key)
        if not previous or timezone.now() - previous >= timedelta(hours=SERVICE_INTEREST_HOURS):
            ServiceInterest.objects.create(service=service)
            _mark_session_timestamp(request, key)
    total_interest = service.interest_events.count()
    return JsonResponse({
        "ok": True,
        "service_id": service.id,
        "interest_total": total_interest,
    })


def _review_salon(slug):
    return get_object_or_404(
        _platform_visible_saloons(Saloon.objects.filter(is_active=True, approval_status=Saloon.APPROVAL_APPROVED)),
        slug=slug,
    )


def _reviews_url(slug):
    return f"{reverse('public_saloon', kwargs={'slug': slug})}#reviews"


def _parse_score(raw, allow_blank):
    try:
        value = int((raw or "").strip())
    except (TypeError, ValueError):
        return None if allow_blank else 0
    if value in (1, 2, 3, 4, 5):
        return value
    return None if allow_blank else 0


def _review_write_page(request, saloon, review=None):
    """Full-page 'Write a Review' (new or edit). POST saves and returns to the Reviews tab."""
    profile = getattr(saloon, "profile", None)
    form = {
        "rating": review.rating if review else 0,
        "review_text": review.review_text if review else "",
        **{key: (getattr(review, key) if review else None) for key in ASPECT_KEYS},
    }
    error = ""
    if request.method == "POST":
        form["rating"] = _parse_score(request.POST.get("rating"), allow_blank=False)
        form["review_text"] = (request.POST.get("review_text") or "").strip()[:REVIEW_TEXT_MAX]
        for key in ASPECT_KEYS:
            form[key] = _parse_score(request.POST.get(key), allow_blank=True)
        if not form["rating"]:
            error = "Please choose your overall star rating."
        elif not form["review_text"]:
            error = "Please write a few words about your visit."
        else:
            if review is None:
                review = SaloonReview(saloon=saloon, reviewer_name=request.user.username[:120])
                messages.success(request, "Thanks for sharing your review.")
            else:
                messages.success(request, "Your review was updated.")
            review.rating = form["rating"]
            review.review_text = form["review_text"]
            for key in ASPECT_KEYS:
                setattr(review, key, form[key])
            review.save()
            return redirect(_reviews_url(saloon.slug))
        messages.error(request, error)

    aspects = [{**aspect, "score": form[aspect["key"]]} for aspect in ASPECTS]
    return render(request, "saloons/review_write.html", {
        "saloon": saloon,
        "profile": profile,
        "display_name": _display_name(saloon, profile),
        "location_label": ", ".join(p for p in [profile.city if profile else "", profile.district.name if profile and profile.district_id else ""] if p),
        "banner_url": saloon.banner_image.url if saloon.banner_image else "",
        "form": form,
        "aspects": aspects,
        "score_labels": SCORE_LABELS,
        "is_edit": review is not None and review.pk is not None,
        "review": review,
        "text_max": REVIEW_TEXT_MAX,
        "back_url": _reviews_url(saloon.slug),
        "seo": build_seo_payload(
            request,
            title=f"Write a review for {_display_name(saloon, profile)} | Elegentra",
            description="Share your experience and help others choose the right salon.",
            robots="noindex,follow",
        ),
    })


def public_saloon_add_review(request, slug):
    saloon = _review_salon(slug)
    if not request.user.is_authenticated:
        if request.method == "POST":
            messages.error(request, "Please log in to submit a review.")
        return redirect(f"{reverse('account_login')}?next={request.path}")
    # One review per person per salon: writing again edits the existing one.
    existing = saloon.reviews.filter(is_visible=True, reviewer_name=request.user.username).first()
    return _review_write_page(request, saloon, existing)


@login_required
def public_saloon_edit_review(request, slug, review_id):
    saloon = _review_salon(slug)
    review = get_object_or_404(SaloonReview, id=review_id, saloon=saloon, is_visible=True)
    if review.reviewer_name != request.user.username:
        messages.error(request, "You can only edit your own review.")
        return redirect(_reviews_url(slug))
    return _review_write_page(request, saloon, review)


@login_required
def public_saloon_delete_review(request, slug, review_id):
    saloon = get_object_or_404(
        Saloon,
        slug=slug,
        is_active=True,
        approval_status=Saloon.APPROVAL_APPROVED,
    )
    review = get_object_or_404(SaloonReview, id=review_id, saloon=saloon, is_visible=True)

    if review.reviewer_name != request.user.username:
        messages.error(request, "You can only delete your own review.")
        return redirect(_reviews_url(slug))

    if request.method == "POST":
        review.delete()
        messages.success(request, "Your review was deleted.")

    return redirect(_reviews_url(slug))


def public_gallery_detail(request, slug, post_id):
    saloon = get_object_or_404(
        Saloon,
        slug=slug,
        is_active=True,
        approval_status=Saloon.APPROVAL_APPROVED,
    )
    profile = getattr(saloon, "profile", None)
    if profile and profile.saloon_name:
        display_name = profile.saloon_name
    elif saloon.name:
        display_name = saloon.name
    else:
        display_name = "Salon"

    post = get_object_or_404(GalleryPost.objects.select_related("service", "service__category"), id=post_id, saloon=saloon)
    if not post.image_media:
        return redirect("public_saloon", slug=saloon.slug)

    if not _is_salon_owner(request, saloon):
        key = f"elegentra_gallery_view:{post.pk}"
        previous = _session_timestamp(request, key)
        if not previous or timezone.now() - previous >= timedelta(hours=PROFILE_VIEW_HOURS):
            GalleryView.objects.create(saloon=saloon, post=post)
            _mark_session_timestamp(request, key)

    posts = _gallery_posts_with_images(saloon)
    post_ids = [p.id for p in posts]
    try:
        index = post_ids.index(post.id)
    except ValueError:
        index = 0

    prev_post = posts[index - 1] if index > 0 else None
    next_post = posts[index + 1] if index + 1 < len(posts) else None

    return render(
        request,
        "saloons/public_gallery_detail.html",
        {
            "saloon": saloon,
            "profile": profile,
            "display_name": display_name,
            "post": post,
            "ordered_posts": posts,
            "selected_post_id": post.id,
            "prev_post": prev_post,
            "next_post": next_post,
            "back_url": reverse("public_saloon", kwargs={"slug": saloon.slug}) + "#gallery",
        },
    )

