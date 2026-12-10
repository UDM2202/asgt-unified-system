import os

from django.core.wsgi import get_wsgi_application

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "asgt_hub.settings.prod")
application = get_wsgi_application()
