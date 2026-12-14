import os

from celery import Celery

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")

app = Celery("codexplain", include=["explainer.tasks"])

# Pull every CELERY_* value from settings.py so Celery is configured in one place.
app.config_from_object("django.conf:settings", namespace="CELERY")

# Without this the worker gives up if Redis isn't ready yet when it boots.
# Celery 6 changes the default, so I'm setting it explicitly to avoid the warning.
app.conf.broker_connection_retry_on_startup = True

# Finds tasks.py inside each app, so I don't have to register tasks by hand.
app.autodiscover_tasks()