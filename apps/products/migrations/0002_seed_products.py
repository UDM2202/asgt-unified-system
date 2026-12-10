from django.db import migrations

PRODUCTS = [
    ("SDH", "sdh", "Sphere Design Hub", "SaaS for structural design and calculations.", "#2f6fb3", 1),
    ("PREP J", "prep-j", "PREP J", "JAMB exam preparation app.", "#2f8f63", 2),
    ("Internal", "internal", "Internal", "Company operations and tooling.", "#7a8794", 3),
]


def create(apps, schema_editor):
    Product = apps.get_model("products", "Product")
    for name, slug, full_name, description, color, order in PRODUCTS:
        Product.objects.update_or_create(
            slug=slug,
            defaults={"name": name, "full_name": full_name, "description": description, "color": color, "order": order},
        )


def remove(apps, schema_editor):
    apps.get_model("products", "Product").objects.filter(slug__in=[p[1] for p in PRODUCTS]).delete()


class Migration(migrations.Migration):
    dependencies = [("products", "0001_initial")]
    operations = [migrations.RunPython(create, remove)]
