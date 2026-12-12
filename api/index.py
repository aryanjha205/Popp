"""Vercel Serverless WSGI entrypoint for Popp PWA with path restoration middleware."""

import os
import sys
from urllib.parse import parse_qsl, urlencode, urlparse

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

from app import app  # noqa: E402


class VercelPathFixer:
    """Restores original PATH_INFO when Vercel rewrites all routes to /api/index."""

    def __init__(self, wsgi_app):
        self.wsgi_app = wsgi_app

    def __call__(self, environ, start_response):
        raw_qs = environ.get("QUERY_STRING", "")
        pairs = parse_qsl(raw_qs, keep_blank_values=True)
        vpath = None
        kept_pairs = []
        for k, v in pairs:
            if k == "__vpath" and vpath is None:
                vpath = v
            else:
                kept_pairs.append((k, v))

        if vpath:
            if not vpath.startswith("/"):
                vpath = f"/{vpath}"
            environ["PATH_INFO"] = vpath
            environ["QUERY_STRING"] = urlencode(kept_pairs)
        elif environ.get("PATH_INFO") in ("", "/api/index"):
            original_uri = (
                environ.get("HTTP_X_FORWARDED_URI")
                or environ.get("HTTP_X_ORIGINAL_URL")
                or environ.get("REQUEST_URI")
                or ""
            )
            if original_uri:
                parsed = urlparse(original_uri)
                if parsed.path and parsed.path != "/api/index":
                    environ["PATH_INFO"] = parsed.path
                    if parsed.query and not raw_qs:
                        environ["QUERY_STRING"] = parsed.query

        return self.wsgi_app(environ, start_response)


app.wsgi_app = VercelPathFixer(app.wsgi_app)
