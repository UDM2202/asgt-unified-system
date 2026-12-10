from django.db import models

from apps.core.models import UUIDModel


class Product(UUIDModel):
    name = models.CharField(max_length=80, unique=True)
    slug = models.SlugField(unique=True)
    full_name = models.CharField(max_length=150, blank=True)
    description = models.TextField(blank=True)
    color = models.CharField(max_length=7, default="#5B6875", help_text="Hex colour for the product marker.")
    order = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ["order", "name"]

    def __str__(self):
        return self.name
