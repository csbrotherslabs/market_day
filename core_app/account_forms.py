"""Account recovery without an ambiguous legacy email identity."""
from django import forms
from django.contrib.auth.forms import PasswordResetForm
from django.contrib.auth.models import User
from core_app.utils.uploads import validate_image_upload


class UniqueEmailPasswordResetForm(PasswordResetForm):
    def get_users(self, email):
        # Legacy duplicate active addresses require assisted resolution in MD2.
        # Never send credentials for several accounts to a single mailbox.
        users = iter(super().get_users(email))
        user = next(users, None)
        if user is not None and next(users, None) is None:
            yield user


class BoundedProfileImageField(forms.ImageField):
    def clean(self, data, initial=None):
        error = validate_image_upload(data)
        if error:
            raise forms.ValidationError(error)
        return super().clean(data, initial)


class AccountSettingsForm(forms.Form):
    first_name = forms.CharField(max_length=150, required=False)
    last_name = forms.CharField(max_length=150, required=False)
    email = forms.EmailField(max_length=254, required=False)
    phone = forms.CharField(max_length=30, required=False)
    theme_preference = forms.ChoiceField(choices=(("light", "Light"), ("dark", "Dark")))
    current_password = forms.CharField(required=False, strip=False)
    profile_image = BoundedProfileImageField(required=False)

    def __init__(self, *args, user, **kwargs):
        super().__init__(*args, **kwargs)
        self.user = user

    def clean_email(self):
        return self.cleaned_data["email"].lower()

    def clean(self):
        data = super().clean()
        email = data.get("email")
        if email is not None and email != self.user.email.lower():
            if not self.user.check_password(data.get("current_password", "")):
                self.add_error("current_password", "Enter your current password to change your email.")
            if email and User.objects.filter(email__iexact=email).exclude(pk=self.user.pk).exists():
                self.add_error("email", "An account with this email already exists.")
        return data
