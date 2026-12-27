"""Browser policy for the demo, including early rejections from the auth layer."""
import secrets
from pathlib import Path

from starlette.datastructures import MutableHeaders
from starlette.responses import HTMLResponse


def demo_page():
    nonce = secrets.token_urlsafe(24)
    web = Path(__file__).parent / "web"
    page = (web / "genie.html").read_text(encoding="utf-8")
    for tag, filename in (("style", "genie.css"), ("script", "genie.js")):
        source = (web / filename).read_text(encoding="utf-8")
        page = page.replace(f"<{tag}>", f'<{tag} nonce="{nonce}">{source}')
    policy = (f"default-src 'none'; script-src 'nonce-{nonce}'; style-src 'nonce-{nonce}'; "
              "connect-src 'self'; img-src 'self'; base-uri 'none'; frame-ancestors 'none'; "
              "form-action 'self'; object-src 'none'")
    return HTMLResponse(page, headers={"Content-Security-Policy": policy})


class SecurityHeaders:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)

        async def secured(message):
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                headers["X-Content-Type-Options"] = "nosniff"
                headers["Referrer-Policy"] = "no-referrer"
                headers["X-Frame-Options"] = "DENY"
                headers.setdefault("Content-Security-Policy", "default-src 'none'; frame-ancestors 'none'")
                if scope["scheme"] == "https":
                    headers["Strict-Transport-Security"] = "max-age=31536000"
            await send(message)

        await self.app(scope, receive, secured)
