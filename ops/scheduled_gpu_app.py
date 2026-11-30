"""Scheduled launch module for the GPU-server workers (RTX and H100); ingest-server workers do not import it."""
from app import celery_app
from gpu_offhours import configure

configure(celery_app)
