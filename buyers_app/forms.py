from django import forms


class DeliveryForm(forms.Form):
    delivery_address = forms.CharField(label="Street / digital address", max_length=255,
        widget=forms.TextInput(attrs={"autocomplete": "street-address", "placeholder": "House number, street or GhanaPost GPS address"}))
    delivery_area = forms.CharField(label="Town or neighbourhood", required=False, max_length=120,
        widget=forms.TextInput(attrs={"autocomplete": "address-level2", "placeholder": "e.g. Osu, Accra"}))
    delivery_phone = forms.CharField(label="Contact phone", max_length=30,
        widget=forms.TextInput(attrs={"autocomplete": "tel", "type": "tel", "placeholder": "Phone number"}))
    delivery_landmark = forms.CharField(label="Landmark / delivery directions", required=False, max_length=255,
        widget=forms.TextInput(attrs={"placeholder": "Nearby landmark (optional)"}))

    def clean(self):
        data = super().clean()
        address, area = data.get("delivery_address"), data.get("delivery_area")
        if address and area:
            address = f"{address}, {area}"
            if len(address) > 255:
                self.add_error("delivery_address", "Address and town together must be at most 255 characters.")
        data["full_address"] = address
        return data


class SupportForm(forms.Form):
    category = forms.ChoiceField(choices=[
        ("Missing item", "Missing item"), ("Product quality", "Product quality"),
        ("Delivery issue", "Delivery issue"), ("Order question", "Order question"), ("Other", "Other")])
    details = forms.CharField(max_length=2000, widget=forms.Textarea(attrs={"rows": 4}))


class CancellationRequestForm(forms.Form):
    details = forms.CharField(label="Reason for cancellation", max_length=2000,
                             widget=forms.Textarea(attrs={"rows": 4}))


class OrderRatingForm(forms.Form):
    score = forms.TypedChoiceField(choices=[(i, str(i)) for i in range(5, 0, -1)], coerce=int, initial=5)
    comment = forms.CharField(required=False, max_length=1000, widget=forms.Textarea(attrs={"rows": 4}))
