"""Vercel Python entrypoint. Vercel serves the FastAPI ASGI app as a single
Fluid-compute function."""

from app.main import app  # noqa: F401
