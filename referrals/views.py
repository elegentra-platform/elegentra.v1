from urllib.parse import quote

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db.models import Count, Q, Sum
from django.shortcuts import redirect, render
from django.urls import reverse

from .forms import PayoutForm
from .models import REWARD_AMOUNT, Referral, Referrer
from .services import COOKIE_MAX_AGE, COOKIE_NAME, SESSION_KEY, find_referrer, normalize_code, progress


def referral_link(request, code):
    """elegentra.com/r/CODE — remember the code, then show the partner page."""
    response = redirect("landing_partner")
    code = normalize_code(code)
    if find_referrer(code):
        request.session[SESSION_KEY] = code
        response.set_cookie(COOKIE_NAME, code, max_age=COOKIE_MAX_AGE, samesite="Lax", httponly=True)
    return response


@login_required
def refer_home(request):
    referrer = Referrer.objects.filter(user=request.user).first()
    if referrer is None or not referrer.has_payout_details or request.GET.get("edit") == "payout":
        return _payout_page(request, referrer)

    referrals = list(referrer.referrals.select_related("saloon").order_by("-created_at"))
    for r in referrals:
        r.progress = progress(r)
    totals = referrer.referrals.aggregate(
        earned=Sum("reward_amount", filter=Q(status=Referral.STATUS_PAID)),
        due=Sum("reward_amount", filter=Q(status=Referral.STATUS_DUE)),
        joined=Count("id", filter=~Q(status=Referral.STATUS_CANCELLED)),
    )
    share_url = request.build_absolute_uri(reverse("referral_link", args=[referrer.code]))
    share_text = (
        f"Elegentra helps salons get found by customers nearby, who contact them directly on WhatsApp. "
        f"Register your salon with my code {referrer.code}: {share_url}"
    )
    return render(request, "referrals/refer_home.html", {
        "active_nav": "account",
        "referrer": referrer,
        "referrals": referrals,
        "earned": totals["earned"] or 0,
        "due": totals["due"] or 0,
        "joined": totals["joined"] or 0,
        "reward": int(REWARD_AMOUNT),
        "share_url": share_url,
        "whatsapp_url": "https://wa.me/?text=" + quote(share_text),
    })


def _payout_page(request, referrer):
    initial = {}
    if referrer:
        initial = {
            "payout_method": referrer.payout_method,
            "upi_id": referrer.upi_id,
            "bank_holder_name": referrer.bank_holder_name,
            "bank_ifsc": referrer.bank_ifsc,
        }
    form = PayoutForm(request.POST or None, initial=initial)
    if request.method == "POST" and form.is_valid():
        is_new = referrer is None or not referrer.has_payout_details
        form.save(request.user)
        messages.success(request, "Your link is ready. Share it with salon owners." if is_new else "Payout details updated.")
        return redirect("refer_home")
    return render(request, "referrals/payout_form.html", {
        "active_nav": "account",
        "form": form,
        "referrer": referrer,
        "is_edit": bool(referrer and referrer.has_payout_details),
        "reward": int(REWARD_AMOUNT),
    })
