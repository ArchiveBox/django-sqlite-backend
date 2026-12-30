import django
from django.conf import settings

settings.configure(
    DATABASES={
        "default": {
            "ENGINE": "django_sqlite_backend",
            "NAME": ":memory:",
            "OPTIONS": {"init_command": "PRAGMA journal_mode=WAL; PRAGMA synchronous=NORMAL;"},
        }
    }
)
django.setup()
