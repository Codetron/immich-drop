"""The static files under /static: no pages, and the admin files only after the login."""

from fastapi import HTTPException
from fastapi.responses import Response
from fastapi.staticfiles import StaticFiles

# Only the admin page loads these
ADMIN_ASSETS = {"menu.js", "email-editor.js"}


class FrontendFiles(StaticFiles):
    """Static files without the pages (each has its own route) and with the admin assets behind the login."""

    async def get_response(self, path: str, scope) -> Response:
        """Serve the file, or 404 as if it did not exist; `path` is already normalized."""
        if path.endswith(".html"):
            raise HTTPException(status_code=404)
        if path not in ADMIN_ASSETS:
            return await super().get_response(path, scope)
        if not scope["session"].get("accessToken"):
            raise HTTPException(status_code=404)
        response = await super().get_response(path, scope)
        # Never kept by a proxy or a CDN, which would hand it to anyone
        response.headers["Cache-Control"] = "private, no-cache"
        return response
