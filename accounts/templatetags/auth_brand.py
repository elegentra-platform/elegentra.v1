"""Small helpers for the branded login page."""
from django import template
from django.core.cache import cache

register = template.Library()

_CACHE_KEY = "auth_brand:category_icons"


@register.simple_tag
def category_icons(limit=6):
    """URLs of the active categories' gold icons (cached 10 min; empty list on any error)."""
    icons = cache.get(_CACHE_KEY)
    if icons is None:
        try:
            from services.models import MainCategory

            icons = [
                c.icon_image.url
                for c in MainCategory.objects.filter(is_active=True)
                .exclude(icon_image="")
                .order_by("display_order", "name")
                if c.icon_image
            ]
        except Exception:
            icons = []
        cache.set(_CACHE_KEY, icons, 600)
    return icons[:limit]
