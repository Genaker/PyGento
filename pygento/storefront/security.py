from urllib.parse import urlsplit

from starlette.datastructures import Headers, MutableHeaders
from starlette.responses import PlainTextResponse

SAFE = {"GET", "HEAD", "OPTIONS"}
# The texts of the admin have styles inside, scripts come only from our own files
POLICY = (
    "default-src 'self'{hosts}; script-src 'self'{hosts}; form-action 'self'{hosts}; style-src 'self' 'unsafe-inline'; img-src * data:; "
    "media-src *; font-src 'self' data:; frame-src https:; object-src 'none'; base-uri 'self'; frame-ancestors 'self'"
)
HEADERS = {"X-Content-Type-Options": "nosniff", "Referrer-Policy": "strict-origin-when-cross-origin"}
DOCS = "/api/docs"


class Security:
    """Refuses forms that another site sends in the name of a visitor, and adds the security headers.

    The browser itself says where a request comes from (Sec-Fetch-Site, Origin), so the pages need no tokens in their forms.
    """

    def __init__(self, app, hosts=()):
        """`hosts`: the sites of the payment providers"""
        self.app = app
        self.policy = POLICY.format(hosts="".join(f" {host}" for host in hosts))

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        if scope["method"] not in SAFE and not self.is_own(Headers(scope=scope)):
            return await PlainTextResponse("This form was sent from another site", 403)(scope, receive, send)

        async def with_headers(message):
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                for name, value in HEADERS.items():
                    headers.setdefault(name, value)
                if scope["path"] != DOCS:
                    headers.setdefault("Content-Security-Policy", self.policy)
            await send(message)

        await self.app(scope, receive, with_headers)

    def is_own(self, headers):
        site = headers.get("sec-fetch-site")
        if site:
            return site in ("same-origin", "none")
        # an old browser, or no browser at all: that one has no cookies of a visitor
        origin = headers.get("origin")
        return not origin or urlsplit(origin).netloc == headers.get("host")
