"""Vercel Python entrypoint.

``pyproject.toml`` sets ``tool.vercel.entrypoint = "main:app"``. The FastAPI
instance lives in ``api.py`` so this file does not occupy the ``app`` module
name that Portfolio-Analyst and the news agents publish.
"""

from api import app

__all__ = ["app"]
