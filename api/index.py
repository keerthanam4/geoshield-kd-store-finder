"""Vercel Python Serverless entrypoint wrapping GeoShield's RequestHandler."""

from __future__ import annotations

import os
import sys

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

from server import RequestHandler


class handler(RequestHandler):
    """Vercel Serverless Function entrypoint for /api/* routes."""
