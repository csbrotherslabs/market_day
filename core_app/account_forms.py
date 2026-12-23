"""Account recovery without an ambiguous legacy email identity."""
from django import forms
from django.contrib.auth.forms import AdminUserCreationForm, PasswordResetForm, UserChangeForm
from django.contrib.auth.password_validation import validate_password
from django.contrib.auth.validators import UnicodeUsernameValidator
from django.core.exceptions import ValidationError
from django.db.models.functions import Lower, Trim
from core_app.identity import MAX_PASSWORD, identity_conflict, identity_key
from core_app.models import IdentityKey
from django.contrib.auth.models import User
from core_app.utils.uploads import validate_image_upload


class UniqueEmailPasswordResetForm(PasswordResetForm):
    def get_users(self, email):
        # The shared claim must identify precisely the account's email, not its username.
        claim = IdentityKey.objects.select_related("user").filter(
            key=identity_key(email), key__exact=Lower(Trim("user__email")),
            user__is_active=True,
        ).first()
        from core_app.auth_security import email_verified
        if claim and claim.user.has_usable_password() and email_verified(claim.user):
            yield claim.user

    def send_mail(self, subject_template_name, email_template_name, context, from_email, to_email, html_email_template_name=None):
        from django.template.loader import render_to_string
        from core_app.auth_security import _send
        subject = "".join(render_to_string(subject_template_name, context).splitlines())
        _send(subject, render_to_string(email_template_name, context), to_email)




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
    current_password = forms.CharField(required=False, strip=False, max_length=MAX_PASSWORD)
    profile_image = BoundedProfileImageField(required=False)

    def __init__(self, *args, user, **kwargs):
        super().__init__(*args, **kwargs)
        self.user = user

    def clean_email(self):
        value = self.cleaned_data["email"].lower()
        if len(value) > 254:
            raise forms.ValidationError("Email is too long.")
        return value

    def clean(self):
        data = super().clean()
        email = data.get("email")
        if email is not None and email != self.user.email.strip().lower():
            if not self.user.check_password(data.get("current_password", "")):
                self.add_error("current_password", "Enter your current password to change your email.")
            if not email:
                self.add_error("email", "Enter a new email address.")
            elif identity_conflict(email, user_id=self.user.pk):
                self.add_error("email", "An account with this email already exists.")
        return data


class RegistrationForm(forms.Form):
    first_name = forms.CharField(max_length=150)
    last_name = forms.CharField(max_length=150, required=False)
    username = forms.CharField(max_length=150, validators=[UnicodeUsernameValidator()])
    email = forms.EmailField(max_length=254)
    phone = forms.CharField(max_length=30, required=False)
    role = forms.ChoiceField(choices=(("BUYER", "Buyer"), ("SELLER", "Seller"), ("DRIVER", "Driver")), required=False, error_messages={"invalid_choice": "Select a public account type."})
    password = forms.CharField(max_length=MAX_PASSWORD, strip=False)
    confirm_password = forms.CharField(max_length=MAX_PASSWORD, strip=False)

    def clean_username(self):
        value = User.normalize_username(self.cleaned_data["username"])
        if len(value) > 150:
            raise forms.ValidationError("Username is too long.")
        UnicodeUsernameValidator()(value)
        return value

    def clean_email(self):
        value = self.cleaned_data["email"].lower()
        if len(value) > 254:
            raise forms.ValidationError("Email is too long.")
        return value

    def clean_role(self):
        return self.cleaned_data["role"] or "BUYER"

    def clean(self):
        data = super().clean()
        username_conflict = identity_conflict(data.get("username"))
        email_conflict = identity_conflict(data.get("email"))
        if username_conflict or email_conflict:
            self.add_error(None, "Account could not be created. Check your details and try again.")
        if data.get("password") is not None and data.get("confirm_password") is not None:
            if data["password"] != data["confirm_password"]:
                self.add_error("confirm_password", "Passwords do not match.")
            else:
                candidate = User(**{field: data.get(field, "") for field in ("username", "email", "first_name", "last_name")})
                try:
                    validate_password(data["password"], candidate)
                except ValidationError as exc:
                    self.add_error("password", exc)
        return data


# Admin forms give an actionable validation error before the database's final
# uniqueness check. Actual role/scoped admin policy is MD2.C/E.
class AdminIdentityValidationMixin:
    def clean(self):
        data = super().clean()
        for field in ("username", "email"):
            value = data.get(field)
            if value and identity_conflict(value, user_id=self.instance.pk):
                self.add_error(field, "This identifier is already in use.")
        return data


class IdentityAdminCreationForm(AdminIdentityValidationMixin, AdminUserCreationForm):
    pass


class IdentityAdminChangeForm(AdminIdentityValidationMixin, UserChangeForm):
    def clean_email(self):
        email = self.cleaned_data["email"]
        if self.instance.pk and email != self.instance.email:
            raise forms.ValidationError("Use the account email confirmation workflow.")
        return email
