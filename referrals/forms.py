from django import forms

from .models import IFSC_RE, UPI_RE, Referrer


class PayoutForm(forms.Form):
    payout_method = forms.ChoiceField(choices=Referrer.PAYOUT_CHOICES, widget=forms.RadioSelect, initial=Referrer.PAYOUT_UPI)
    upi_id = forms.CharField(required=False, max_length=120)
    bank_holder_name = forms.CharField(required=False, max_length=120)
    bank_account_number = forms.CharField(required=False, max_length=24)
    bank_account_number_confirm = forms.CharField(required=False, max_length=24)
    bank_ifsc = forms.CharField(required=False, max_length=11)
    agree = forms.BooleanField(required=True, error_messages={"required": "Please accept the Refer & Earn terms."})

    def clean(self):
        data = super().clean()
        method = data.get("payout_method")
        if method == Referrer.PAYOUT_UPI:
            upi = (data.get("upi_id") or "").strip().replace(" ", "")
            digits = upi.removeprefix("+91")
            if digits.isdigit() and len(digits) == 10 and digits[0] in "6789":
                upi = digits  # a GPay / PhonePe number
            elif not UPI_RE.match(upi):
                self.add_error("upi_id", "Enter a UPI ID like name@okaxis, or a 10-digit GPay number.")
            data["upi_id"] = upi
        elif method == Referrer.PAYOUT_BANK:
            name = " ".join((data.get("bank_holder_name") or "").split())
            account = (data.get("bank_account_number") or "").replace(" ", "")
            confirm = (data.get("bank_account_number_confirm") or "").replace(" ", "")
            ifsc = (data.get("bank_ifsc") or "").strip().upper()
            if len(name) < 3:
                self.add_error("bank_holder_name", "Enter the name exactly as it appears on the bank account.")
            if not (account.isdigit() and 9 <= len(account) <= 18):
                self.add_error("bank_account_number", "Enter a valid account number (9–18 digits).")
            elif account != confirm:
                self.add_error("bank_account_number_confirm", "The two account numbers don't match.")
            if not IFSC_RE.match(ifsc):
                self.add_error("bank_ifsc", "Enter a valid 11-character IFSC, like SBIN0001234.")
            data.update(bank_holder_name=name, bank_account_number=account, bank_ifsc=ifsc)
        return data

    def save(self, user):
        data = self.cleaned_data
        referrer, _ = Referrer.objects.get_or_create(user=user)
        referrer.payout_method = data["payout_method"]
        if referrer.payout_method == Referrer.PAYOUT_UPI:
            referrer.upi_id = data["upi_id"]
        else:
            referrer.bank_holder_name = data["bank_holder_name"]
            referrer.bank_account_number = data["bank_account_number"]
            referrer.bank_ifsc = data["bank_ifsc"]
        referrer.save()
        return referrer
