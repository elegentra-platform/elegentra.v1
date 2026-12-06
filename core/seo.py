import json

from django.conf import settings
from django.templatetags.static import static
from django.utils.html import strip_tags
from django.utils.text import Truncator


BRAND_NAME = "Elegentra"
DEFAULT_DESCRIPTION = (
    "Discover salons, spas, and beauty professionals near you on Elegentra. "
    "Explore services, reviews, timings, and contact details in one place."
)


def build_absolute_url(request, path=None):
    if path and str(path).startswith(("http://", "https://")):
        return str(path)

    site_url = getattr(settings, "SITE_URL", "").rstrip("/")
    if site_url:
        if path:
            normalized = str(path)
            if not normalized.startswith("/"):
                normalized = f"/{normalized}"
            return f"{site_url}{normalized}"
        return site_url

    return request.build_absolute_uri(path or request.get_full_path())


def canonicalize_url(url):
    if "?" not in url and "#" not in url:
        return url
    return url.split("?", 1)[0].split("#", 1)[0]


def truncate_text(value, length=160):
    cleaned = " ".join(strip_tags(value or "").split())
    if not cleaned:
        cleaned = DEFAULT_DESCRIPTION
    return Truncator(cleaned).chars(length)


def build_image_url(request, image_url=None):
    if image_url:
        chosen = image_url
    else:
        try:
            chosen = static(OG_IMAGE_PATH)
        except Exception:
            chosen = f"{settings.STATIC_URL.rstrip('/')}/{OG_IMAGE_PATH}"
    return build_absolute_url(request, chosen)


def build_seo_payload(
    request,
    *,
    title,
    description="",
    canonical_url="",
    image_url="",
    robots="index,follow",
    og_type="website",
    json_ld=None,
):
    canonical = canonicalize_url(canonical_url or build_absolute_url(request))
    final_description = truncate_text(description)
    absolute_image = build_image_url(request, image_url)
    payload = {
        "title": title,
        "description": final_description,
        "canonical_url": canonical,
        "image_url": absolute_image,
        "robots": robots,
        "og_type": og_type,
        "site_name": BRAND_NAME,
    }
    if json_ld:
        payload["json_ld"] = json.dumps(json_ld, ensure_ascii=True)
    return payload


# ---------------------------------------------------------------------------
# Structured data shared across pages (Google rich results + AI search)
# ---------------------------------------------------------------------------

CONTACT_EMAIL = "hello.elegentra@gmail.com"
OG_IMAGE_PATH = "landing/og-elegentra.png"

# Most specific schema.org type for a salon, from its service categories.
_SALON_TYPES = [
    ("spa", "DaySpa"),
    ("massage", "DaySpa"),
    ("nail", "NailSalon"),
    ("tattoo", "TattooParlor"),
    ("hair", "HairSalon"),
    ("haircut", "HairSalon"),
]


def salon_schema_type(category_names):
    """HairSalon / DaySpa / NailSalon / TattooParlor / BeautySalon, from the salon's main categories."""
    counts = {}
    for name in category_names:
        lowered = (name or "").lower()
        for needle, schema_type in _SALON_TYPES:
            if needle in lowered:
                counts[schema_type] = counts.get(schema_type, 0) + 1
                break
        else:
            counts["BeautySalon"] = counts.get("BeautySalon", 0) + 1
    if not counts:
        return "BeautySalon"
    return max(counts.items(), key=lambda item: item[1])[0]


def og_image_url(request):
    return build_absolute_url(request, static(OG_IMAGE_PATH))


def organization_ld(request):
    home = build_absolute_url(request, "/")
    return {
        "@context": "https://schema.org",
        "@type": "Organization",
        "@id": f"{home.rstrip('/')}/#organization",
        "name": BRAND_NAME,
        "url": home,
        "logo": build_absolute_url(request, static("images/logo-square.png")),
        "image": og_image_url(request),
        "description": (
            "Elegentra is a beauty and wellness discovery platform in India. People find verified salons, spas, "
            "barbers and beauty professionals near them, compare real photos, services, prices and reviews, "
            "and contact the salon directly on WhatsApp."
        ),
        "email": CONTACT_EMAIL,
        "areaServed": {"@type": "Country", "name": "India"},
        "contactPoint": {
            "@type": "ContactPoint",
            "contactType": "customer support",
            "email": CONTACT_EMAIL,
            "availableLanguage": ["English"],
        },
    }


def website_ld(request, search_path):
    home = build_absolute_url(request, "/")
    return {
        "@context": "https://schema.org",
        "@type": "WebSite",
        "@id": f"{home.rstrip('/')}/#website",
        "name": BRAND_NAME,
        "url": home,
        "publisher": {"@id": f"{home.rstrip('/')}/#organization"},
        "potentialAction": {
            "@type": "SearchAction",
            "target": {
                "@type": "EntryPoint",
                "urlTemplate": build_absolute_url(request, search_path) + "?q={search_term_string}",
            },
            "query-input": "required name=search_term_string",
        },
    }


def breadcrumb_ld(request, items):
    """items: [(name, path_or_url), ...] from the top level down; empty names/paths are skipped."""
    elements = []
    for name, path in items:
        if not name or not path:
            continue
        elements.append({
            "@type": "ListItem",
            "position": len(elements) + 1,
            "name": name,
            "item": canonicalize_url(build_absolute_url(request, path)),
        })
    if len(elements) < 2:
        return None
    return {"@context": "https://schema.org", "@type": "BreadcrumbList", "itemListElement": elements}


def json_ld_list(*blocks):
    """Several JSON-LD blocks in one script tag (a JSON array), dropping empty ones."""
    blocks = [block for block in blocks if block]
    if not blocks:
        return None
    return blocks if len(blocks) > 1 else blocks[0]
