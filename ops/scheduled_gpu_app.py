"""Dedicated RTX launch module; H100 and old-host workers do not import it."""
from app import celery_app
from gpu_offhours import configure

configure(celery_app)
