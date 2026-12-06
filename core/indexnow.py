"""
IndexNow: tell Bing (which powers ChatGPT search), Yandex and others the moment a public
page appears, changes or disappears, instead of waiting days for them to crawl.
https://www.indexnow.org — the key is public by design (served at /<key>.txt).
"""
import json
import logging
import sys
import threading
import urllib.request
from urllib.parse import urlparse

from django.conf import settings
from django.http import Http404, HttpResponse

logger = logging.getLogger(__name__)

ENDPOINT = "https://api.indexnow.org/indexnow"
MAX_URLS = 10000


def _key():
    return getattr(settings, "INDEXNOW_KEY", "")


def _enabled():
    if not _key() or not getattr(settings, "SITE_URL", ""):
        return False
    if settings.DEBUG or sys.argv[1:2] == ["test"]:
        return False
    return getattr(settings, "INDEXNOW_ENABLED", True)


def key_file(request, key):
    if not _key() or key != _key():
        raise Http404()
    return HttpResponse(_key(), content_type="text/plain")


def _post(urls):
    site = settings.SITE_URL.rstrip("/")
    body = json.dumps({
        "host": urlparse(site).netloc,
        "key": _key(),
        "keyLocation": f"{site}/{_key()}.txt",
        "urlList": urls,
    }).encode("utf-8")
    request = urllib.request.Request(
        ENDPOINT, data=body, method="POST", headers={"Content-Type": "application/json; charset=utf-8"}
    )
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            logger.info("IndexNow: sent %s url(s), status %s", len(urls), response.status)
            return response.status
    except Exception as exc:  # never break the page that triggered it
        logger.warning("IndexNow submit failed: %s", exc)
        return None


def submit_urls(urls, wait=False):
    """Queue public URLs (absolute, on SITE_URL) for search engines. Returns the number sent."""
    site = getattr(settings, "SITE_URL", "").rstrip("/")
    clean = []
    for url in urls:
        if url and url.startswith(site + "/") and url not in clean:
            clean.append(url)
    clean = clean[:MAX_URLS]
    if not clean or not _enabled():
        return 0
    if wait:
        _post(clean)
    else:
        threading.Thread(target=_post, args=(clean,), daemon=True).start()
    return len(clean)


def salon_url(saloon):
    from django.urls import reverse

    if not saloon.slug:
        return ""
    return settings.SITE_URL.rstrip("/") + reverse("public_saloon", kwargs={"slug": saloon.slug})
