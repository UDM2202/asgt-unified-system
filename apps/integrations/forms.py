import re

from django import forms

from apps.products.models import Product

from .models import IntegrationConfig

SECRET = forms.PasswordInput(render_value=False, attrs={"autocomplete": "new-password", "spellcheck": "false"})
KEEP = "Leave empty to keep the saved value."


class IntegrationForm(forms.Form):
    """Secrets are write-only: a blank secret field keeps whatever is stored."""

    secret_fields: tuple = ()
    option_fields: tuple = ()

    is_active = forms.BooleanField(required=False, label="Turned on")

    def __init__(self, *args, config=None, **kwargs):
        self.config = config
        initial = {"is_active": config.is_active if config else False}
        if config:
            initial.update({k: config.options.get(k, "") for k in self.option_fields})
        super().__init__(*args, initial=initial, **kwargs)
        for name in self.secret_fields:
            hint = config.secret_hint(name) if config else ""
            self.fields[name].help_text = f"Saved ({hint}). {KEEP}" if hint else self.fields[name].help_text

    def stored(self, name):
        return (self.config.credentials.get(name) if self.config else "") or ""

    def merged_credentials(self):
        creds = dict(self.config.credentials) if self.config else {}
        for name in self.secret_fields:
            if value := (self.cleaned_data.get(name) or "").strip():
                creds[name] = value
        return creds

    def options(self):
        return {k: self.cleaned_data.get(k) for k in self.option_fields}

    def save(self, provider, user):
        config = self.config or IntegrationConfig(provider=provider)
        config.credentials = self.merged_credentials()
        config.options = self.options()
        config.is_active = self.cleaned_data["is_active"]
        config.updated_by = user
        config.save()
        return config


class GitHubForm(IntegrationForm):
    secret_fields = ("webhook_secret",)
    option_fields = ("repositories",)

    webhook_secret = forms.CharField(
        required=False, widget=SECRET, label="Webhook secret",
        help_text="Any long random string. Paste the same value into GitHub's webhook settings.",
    )
    repositories = forms.CharField(
        required=False,
        label="Repositories",
        widget=forms.Textarea(attrs={"rows": 4, "placeholder": "asgt/sdh-web = sdh\nasgt/prepj-mobile = prep-j", "spellcheck": "false"}),
        help_text="One per line: owner/repo = product. Events from these repositories are tagged with that product.",
    )

    def __init__(self, *args, config=None, **kwargs):
        super().__init__(*args, config=config, **kwargs)
        if config and isinstance(config.options.get("repositories"), dict):
            self.initial["repositories"] = "\n".join(f"{r} = {p}" for r, p in config.options["repositories"].items())

    def clean_repositories(self):
        mapping = {}
        slugs = set(Product.objects.values_list("slug", flat=True))
        for n, line in enumerate((self.cleaned_data.get("repositories") or "").splitlines(), start=1):
            if not line.strip():
                continue
            repo, sep, slug = (part.strip() for part in line.partition("="))
            if not sep or not re.match(r"^[\w.-]+/[\w.-]+$", repo):
                raise forms.ValidationError(f"Line {n}: write it as owner/repo = product.")
            if slug not in slugs:
                raise forms.ValidationError(f"Line {n}: “{slug}” isn't a product. Use one of {', '.join(sorted(slugs))}.")
            mapping[repo.lower()] = slug
        return mapping

    def clean(self):
        cleaned = super().clean()
        if cleaned.get("is_active") and not (cleaned.get("webhook_secret") or self.stored("webhook_secret")):
            self.add_error("webhook_secret", "Set a webhook secret before turning GitHub on.")
        return cleaned


class SlackForm(IntegrationForm):
    secret_fields = ("webhook_url", "bot_token")
    option_fields = ("default_channel",)

    webhook_url = forms.CharField(
        required=False, widget=SECRET, label="Incoming webhook URL",
        help_text="Simplest option. Messages go to the channel the webhook was made for.",
    )
    bot_token = forms.CharField(
        required=False, widget=SECRET, label="Bot token",
        help_text="Starts with xoxb-. Lets rules post to any channel the bot has been added to.",
    )
    default_channel = forms.CharField(required=False, label="Default channel", widget=forms.TextInput(attrs={"placeholder": "#general"}))

    def clean_webhook_url(self):
        url = (self.cleaned_data.get("webhook_url") or "").strip()
        if url and not url.startswith("https://hooks.slack.com/"):
            raise forms.ValidationError("Slack webhook URLs start with https://hooks.slack.com/")
        return url

    def clean_bot_token(self):
        token = (self.cleaned_data.get("bot_token") or "").strip()
        if token and not token.startswith("xoxb-"):
            raise forms.ValidationError("Bot tokens start with xoxb-.")
        return token

    def clean(self):
        cleaned = super().clean()
        has_any = any(cleaned.get(k) or self.stored(k) for k in self.secret_fields)
        if cleaned.get("is_active") and not has_any:
            raise forms.ValidationError("Add a webhook URL or a bot token before turning Slack on.")
        return cleaned


class WhatsAppForm(IntegrationForm):
    secret_fields = ("access_token",)
    option_fields = ("mode", "phone_number_id", "api_version")

    mode = forms.ChoiceField(
        choices=[("mock", "Test mode (messages are logged, not sent)"), ("live", "Live (WhatsApp Cloud API)")],
        label="Mode",
    )
    phone_number_id = forms.CharField(required=False, label="Phone number ID", help_text="From Meta's WhatsApp API setup page.")
    api_version = forms.CharField(required=False, label="Graph API version", widget=forms.TextInput(attrs={"placeholder": "v21.0"}))
    access_token = forms.CharField(required=False, widget=SECRET, label="Access token", help_text="A permanent system user token.")

    def clean(self):
        cleaned = super().clean()
        if cleaned.get("mode") == "live" and cleaned.get("is_active"):
            if not cleaned.get("phone_number_id"):
                self.add_error("phone_number_id", "Live mode needs the phone number ID.")
            if not (cleaned.get("access_token") or self.stored("access_token")):
                self.add_error("access_token", "Live mode needs an access token.")
        return cleaned


# Email uses the SMTP settings in EMAIL_URL (.env), so it has no form here.
FORMS = {"github": GitHubForm, "slack": SlackForm, "whatsapp": WhatsAppForm}
