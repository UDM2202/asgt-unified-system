from django import forms
from django.contrib.auth import authenticate, password_validation

from apps.products.models import Product

from .models import Role, User
from .permissions import can_assign_role


class LoginForm(forms.Form):
    email = forms.EmailField(widget=forms.EmailInput(attrs={"autocomplete": "email", "autofocus": True}))
    password = forms.CharField(widget=forms.PasswordInput(attrs={"autocomplete": "current-password"}))

    def __init__(self, request=None, *args, **kwargs):
        self.request = request
        self.user = None
        super().__init__(*args, **kwargs)

    def clean(self):
        email = (self.cleaned_data.get("email") or "").lower()
        password = self.cleaned_data.get("password")
        if not email or not password:
            return self.cleaned_data
        self.user = authenticate(self.request, email=email, password=password)
        if self.user is None:
            pending = User.objects.filter(email=email, is_active=False).first()
            if pending and pending.check_password(password):
                if pending.is_pending:
                    raise forms.ValidationError(
                        "Your account is waiting for approval. You'll get an email once an admin lets you in."
                    )
                raise forms.ValidationError("This account has been deactivated. Contact an admin.")
            raise forms.ValidationError("That email and password don't match an account.")
        return self.cleaned_data


class SignupForm(forms.ModelForm):
    password = forms.CharField(
        widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}),
        help_text="At least 10 characters.",
    )

    class Meta:
        model = User
        fields = ["full_name", "email"]
        labels = {"full_name": "Full name", "email": "Work email"}

    def clean_email(self):
        email = self.cleaned_data["email"].lower()
        if User.objects.filter(email=email).exists():
            raise forms.ValidationError("An account with this email already exists. Try logging in instead.")
        return email

    def clean(self):
        cleaned = super().clean()
        if cleaned.get("password"):
            probe = User(email=cleaned.get("email", ""), full_name=cleaned.get("full_name", ""))
            try:
                password_validation.validate_password(cleaned["password"], probe)
            except forms.ValidationError as exc:
                self.add_error("password", exc)
        return cleaned

    def save(self, commit=True):
        user = super().save(commit=False)
        user.set_password(self.cleaned_data["password"])
        user.is_active = False
        user.role = Role.STAFF
        if commit:
            user.save()
        return user


class _AccessFields(forms.ModelForm):
    """Role and product access, limited by what the acting user may grant."""

    products = forms.ModelMultipleChoiceField(
        queryset=Product.objects.all(), required=False, widget=forms.CheckboxSelectMultiple
    )

    def __init__(self, *args, actor=None, **kwargs):
        self.actor = actor
        super().__init__(*args, **kwargs)
        self.fields["role"].choices = [c for c in Role.choices if can_assign_role(actor, c[0])]

    def clean_role(self):
        role = self.cleaned_data["role"]
        if not can_assign_role(self.actor, role):
            raise forms.ValidationError("You can't give people this role.")
        return role


class InviteForm(_AccessFields):
    class Meta:
        model = User
        fields = ["full_name", "email", "role", "products"]
        labels = {"full_name": "Full name"}

    def clean_email(self):
        email = self.cleaned_data["email"].lower()
        if User.objects.filter(email=email).exists():
            raise forms.ValidationError("Someone with this email already has an account.")
        return email


class UserAccessForm(_AccessFields):
    class Meta:
        model = User
        fields = ["full_name", "role", "products"]
        labels = {"full_name": "Full name"}


class ProfileForm(forms.ModelForm):
    class Meta:
        model = User
        fields = ["full_name", "phone", "weekly_report"]
        labels = {"full_name": "Full name"}
        widgets = {"phone": forms.TextInput(attrs={"type": "tel", "placeholder": "+2348012345678"})}

    def clean_phone(self):
        import re

        phone = re.sub(r"[\s()-]", "", self.cleaned_data.get("phone", ""))
        if phone and not re.match(r"^\+[1-9]\d{7,14}$", phone):
            raise forms.ValidationError("Use international format with the country code, like +2348012345678.")
        return phone
