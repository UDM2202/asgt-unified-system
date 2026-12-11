import re
import uuid

from django.contrib.auth.models import AbstractBaseUser, BaseUserManager, PermissionsMixin
from django.db import models
from django.utils import timezone


class Role(models.TextChoices):
    ADMIN = "admin", "Admin"
    MANAGER = "manager", "Manager"
    STAFF = "staff", "Staff"


class UserManager(BaseUserManager):
    use_in_migrations = True

    def pending(self):
        """Self sign-ups that an Admin or Manager hasn't approved yet."""
        return self.filter(is_active=False, approved_at__isnull=True)

    def create_user(self, email, password=None, **extra):
        if not email:
            raise ValueError("Users need an email address.")
        user = self.model(email=self.normalize_email(email).lower(), **extra)
        if password:
            user.set_password(password)
        else:
            user.set_unusable_password()
        user.save(using=self._db)
        return user

    def create_superuser(self, email, password=None, **extra):
        extra.update(role=Role.ADMIN, is_staff=True, is_superuser=True, is_active=True)
        return self.create_user(email, password, **extra)


class User(AbstractBaseUser, PermissionsMixin):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    email = models.EmailField(unique=True)
    full_name = models.CharField(max_length=150)
    role = models.CharField(max_length=20, choices=Role.choices, default=Role.STAFF)
    is_active = models.BooleanField(default=True)
    is_staff = models.BooleanField(default=False, help_text="Can open the Django admin.")
    date_joined = models.DateTimeField(default=timezone.now)
    approved_at = models.DateTimeField(null=True, blank=True)
    handle = models.SlugField(
        max_length=40, unique=True, help_text="Used for @mentions. Generated from the email address."
    )
    phone = models.CharField(
        "WhatsApp number", max_length=20, blank=True, help_text="International format, like +2348012345678."
    )
    weekly_report = models.BooleanField(
        "Email me the weekly report",
        default=False,
        help_text="Sent on Monday mornings: what was completed last week, what's overdue and what's due next.",
    )
    products = models.ManyToManyField(
        "products.Product", blank=True, related_name="members", help_text="Products this person can see."
    )

    objects = UserManager()

    USERNAME_FIELD = "email"
    EMAIL_FIELD = "email"
    REQUIRED_FIELDS = ["full_name"]

    class Meta:
        ordering = ["full_name"]

    def __str__(self):
        return self.full_name or self.email

    def get_full_name(self):
        return self.full_name

    def save(self, *args, **kwargs):
        if not self.handle:
            self.handle = self._unique_handle()
        super().save(*args, **kwargs)

    def _unique_handle(self):
        base = re.sub(r"[^a-z0-9.-]", "", self.email.split("@")[0].lower())[:32] or "user"
        handle, n = base, 2
        while User.objects.filter(handle=handle).exclude(pk=self.pk).exists():
            handle, n = f"{base}{n}", n + 1
        return handle

    @property
    def is_pending(self):
        return not self.is_active and self.approved_at is None

    @property
    def is_invited(self):
        """Invited but hasn't set a password yet."""
        return self.is_active and not self.has_usable_password()

    def get_short_name(self):
        return self.full_name.split(" ")[0] if self.full_name else self.email
