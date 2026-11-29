import re

from PIL import Image

from django import forms
from django.contrib.auth.forms import UserCreationForm
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils.translation import gettext_lazy as _

from core.models import CustomUser


MAX_PROFILE_PHOTO_BYTES = 10 * 1024 * 1024
MAX_PROFILE_PHOTO_PIXELS = 40_000_000
PROFILE_PHOTO_FORMATS = {"JPEG", "PNG", "WEBP"}


class ProfilePhotoField(forms.ImageField):
    default_error_messages = {
        **forms.ImageField.default_error_messages,
        "invalid_image": _("Choose a valid JPG, PNG, or WebP image."),
        "file_too_large": _("Profile photo must be 10 MB or smaller."),
        "image_too_large": _("This image is too large. Choose an image smaller than 40 megapixels."),
    }

    def to_python(self, data):
        if getattr(data, "size", 0) > MAX_PROFILE_PHOTO_BYTES:
            raise ValidationError(self.error_messages["file_too_large"], code="file_too_large")
        image_file = super().to_python(data)
        if image_file is None:
            return image_file
        try:
            with Image.open(image_file) as image:
                if image.format not in PROFILE_PHOTO_FORMATS:
                    raise ValidationError(self.error_messages["invalid_image"], code="invalid_image")
                if image.width * image.height > MAX_PROFILE_PHOTO_PIXELS:
                    raise ValidationError(self.error_messages["image_too_large"], code="image_too_large")
                image.verify()
        except (OSError, ValueError, Image.DecompressionBombError):
            raise ValidationError(self.error_messages["invalid_image"], code="invalid_image")
        image_file.seek(0)
        return image_file


def validate_phone_number(value):
    """Accept common Bangladeshi and international phone formats."""
    if not value:
        return value
    compact = re.sub(r"[\s()-]", "", value)
    if not re.fullmatch(r"\+?\d{7,15}", compact):
        raise ValidationError(
            _("Enter a valid phone number using 7 to 15 digits, optionally starting with +.")
        )
    return compact


class CustomRegistrationForm(UserCreationForm):
    ROLE_CHOICES = [
        (CustomUser.RoleChoices.DONOR, _("Donor")),
        (CustomUser.RoleChoices.NGO, _("NGO")),
        (CustomUser.RoleChoices.VOLUNTEER, _("Volunteer")),
    ]

    full_name = forms.CharField(
        max_length=255,
        label=_("Full name"),
        widget=forms.TextInput(attrs={"autocomplete": "name", "placeholder": _("Your full name")}),
    )
    email = forms.EmailField(
        label=_("Email address"),
        widget=forms.EmailInput(
            attrs={"autocomplete": "email", "placeholder": "you@example.com"}
        )
    )
    phone_number = forms.CharField(
        max_length=20,
        label=_("Phone number"),
        required=False,
        validators=[validate_phone_number],
        widget=forms.TextInput(
            attrs={"autocomplete": "tel", "placeholder": "+8801XXXXXXXXX"}
        ),
    )
    role = forms.ChoiceField(choices=ROLE_CHOICES, label=_("I want to join as"))
    profile_pic = ProfilePhotoField(required=False, label=_("Profile photo"))

    class Meta:
        model = CustomUser
        fields = (
            "full_name",
            "email",
            "phone_number",
            "role",
            "profile_pic",
            "password1",
            "password2",
        )

    def clean_email(self):
        email = self.cleaned_data["email"].strip().lower()
        if CustomUser.objects.filter(email__iexact=email).exists():
            raise forms.ValidationError(_("An account with this email already exists."))
        return email

    def clean_full_name(self):
        full_name = self.cleaned_data["full_name"].strip()
        if len(full_name) < 2:
            raise forms.ValidationError(_("Enter your full name."))
        return full_name

    def clean_phone_number(self):
        value = self.cleaned_data.get("phone_number", "")
        return validate_phone_number(value.strip()) if value else None

    def save(self, commit=True):
        user = super().save(commit=False)
        user.full_name = self.cleaned_data["full_name"]
        user.email = self.cleaned_data["email"]
        user.phone_number = self.cleaned_data.get("phone_number") or None
        user.role = self.cleaned_data["role"]
        user.profile_pic = self.cleaned_data.get("profile_pic")
        if commit:
            user.save()
        return user


class CustomLoginForm(forms.Form):
    identifier = forms.CharField(
        label=_("Email or phone number"),
        widget=forms.TextInput(
            attrs={
                "autocomplete": "username",
                "placeholder": "you@example.com or +8801XXXXXXXXX",
            }
        ),
    )
    password = forms.CharField(
        label=_("Password"),
        widget=forms.PasswordInput(
            attrs={"autocomplete": "current-password", "placeholder": _("Enter your password")}
        )
    )


class ProfileUpdateForm(forms.ModelForm):
    profile_pic = ProfilePhotoField(required=False, label=_("Profile photo"))
    remove_profile_pic = forms.BooleanField(required=False, label=_("Remove profile photo"))

    class Meta:
        model = CustomUser
        fields = ("full_name", "phone_number", "profile_pic")
        labels = {
            "full_name": _("Full name"),
            "phone_number": _("Phone number"),
            "profile_pic": _("Profile photo"),
        }
        widgets = {
            "full_name": forms.TextInput(attrs={"autocomplete": "name"}),
            "phone_number": forms.TextInput(
                attrs={"autocomplete": "tel", "placeholder": "+8801XXXXXXXXX"}
            ),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        previous_photo = self.instance.profile_pic
        self.previous_profile_pic_name = previous_photo.name if previous_photo else None
        self.previous_profile_pic_storage = previous_photo.storage if previous_photo else None

    def clean_full_name(self):
        full_name = self.cleaned_data["full_name"].strip()
        if len(full_name) < 2:
            raise forms.ValidationError(_("Enter your full name."))
        return full_name

    def clean_phone_number(self):
        value = self.cleaned_data.get("phone_number", "")
        return validate_phone_number(value.strip()) if value else None

    def save(self, commit=True):
        previous_photo_name = self.previous_profile_pic_name
        previous_photo_storage = self.previous_profile_pic_storage
        has_new_photo = bool(self.files.get("profile_pic"))

        user = super().save(commit=False)
        if self.cleaned_data.get("remove_profile_pic") and not has_new_photo:
            user.profile_pic = None
        if commit:
            user.save()
            current_photo_name = user.profile_pic.name if user.profile_pic else None
            if previous_photo_name and previous_photo_name != current_photo_name:
                def delete_previous_photo():
                    previous_photo_storage.delete(previous_photo_name)
                    cache.delete(f"profile-avatar:{previous_photo_name}")

                transaction.on_commit(delete_previous_photo)
        return user

