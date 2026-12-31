"""The shop: pages, JSON API (/api, its description is at /api/docs) and Magento's GraphQL.

uvicorn pygento.storefront.app:app --port 4100 --workers 4
"""

import logging
import secrets

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException
from starlette.middleware.gzip import GZipMiddleware
from starlette.middleware.sessions import SessionMiddleware
from starlette.staticfiles import StaticFiles

from pygento.errors import NotAnswered
from pygento.graphql.app import graphql_router
from pygento.magento import Magento
from pygento.storefront.account_pages import LOGIN, account_pages
from pygento.storefront.api import api
from pygento.storefront.cart_pages import cart_pages
from pygento.storefront.checkout_pages import checkout_pages
from pygento.storefront.magento_api import MagentoDown, Refused
from pygento.storefront.pages import anything, pages
from pygento.storefront.payments import OFFLINE
from pygento.storefront.security import Security
from pygento.storefront.settings import Settings
from pygento.storefront.shop import Shop
from pygento.storefront.view import View
from pygento.storefront.visitor import Visitor

log = logging.getLogger(__name__)
TWO_WEEKS = 14 * 24 * 3600
TEXTS = {
    404: ("Page not found", "The page has moved, or it was never here."),
    503: ("Back in a moment", "The shop cannot show this page now. Please try again."),
}


class StaticForAYear(StaticFiles):
    def file_response(self, *args, **kwargs):
        response = super().file_response(*args, **kwargs)
        response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        return response


def create_app(magento, settings=None, payments=OFFLINE, magento_api=None):
    settings = settings or Settings.from_env()
    app = FastAPI(
        title="PyGento", description="The JSON API of the shop", docs_url="/api/docs", redoc_url=None, openapi_url="/api/openapi.json"
    )
    app.state.shop = Shop.of(magento, settings, payments, magento_api)
    app.state.view = View(app.state.shop)
    # the last one is the first that a request meets
    app.add_middleware(
        SessionMiddleware,
        secret_key=settings.secret or secrets.token_hex(32),
        session_cookie="shop",
        max_age=TWO_WEEKS,
        same_site="lax",
        https_only=settings.secure_cookie,
    )
    app.add_middleware(Security, hosts=app.state.shop.payments.hosts)
    app.add_middleware(GZipMiddleware, minimum_size=1000)
    add_errors(app)

    @app.get("/health", include_in_schema=False)
    async def health():
        return {"ok": True}

    app.include_router(api)
    app.include_router(graphql_router(magento))
    static = StaticForAYear(directory=app.state.view.folders[0] / "static", check_dir=False)
    static.all_directories = [folder / "static" for folder in app.state.view.folders]
    app.mount("/static", static)
    for router in (pages, cart_pages, checkout_pages, account_pages, anything):
        app.include_router(router)
    return app


def add_errors(app):
    def is_api(request):
        return request.url.path.startswith("/api/")

    async def error_page(request, status, title=None, text=None):
        """In the frame of the shop; when that is what broke, without it"""
        title, text = title or TEXTS.get(status, ("Something went wrong", ""))[0], text or TEXTS.get(status, ("", "Please try again."))[1]
        try:
            return await run_in_threadpool(
                lambda: request.app.state.view.page(request, Visitor(request), "error.html", status, title=title, text=text)
            )
        except Exception:
            log.exception("The error page")
            return HTMLResponse(f"<!doctype html><title>{title}</title><h1>{title}</h1><p>{text}</p>", status)

    @app.exception_handler(HTTPException)
    async def http(request: Request, problem: HTTPException):
        if is_api(request):
            return JSONResponse({"detail": problem.detail}, problem.status_code, problem.headers)
        return await error_page(request, problem.status_code)

    @app.exception_handler(RequestValidationError)
    async def wrong_input(request: Request, problem: RequestValidationError):
        if is_api(request):
            # what was sent is not repeated: it can be a password
            return JSONResponse({"detail": [{key: one[key] for key in ("loc", "msg", "type")} for one in problem.errors()]}, 422)
        return await error_page(request, 404)

    @app.exception_handler(Refused)
    async def refused(request: Request, problem: Refused):
        if is_api(request):
            return JSONResponse({"detail": str(problem)}, 404 if problem.is_missing else 401 if problem.is_login else 422)
        if problem.is_login:
            return RedirectResponse(LOGIN, 303)
        return await error_page(request, 422, "This did not work", str(problem))

    @app.exception_handler(MagentoDown)
    @app.exception_handler(NotAnswered)
    async def no_answer(request: Request, problem: Exception):
        log.error("%s %s: %s %s", request.method, request.url.path, type(problem).__name__, problem)
        if is_api(request):
            return JSONResponse({"detail": "The shop cannot answer this now"}, 503)
        return await error_page(request, 503)


def __getattr__(name):
    # `app` connects to the database when a server asks for it, not when a test imports this file
    if name == "app":
        globals()["app"] = create_app(Magento.connect())
        return globals()["app"]
    raise AttributeError(name)
