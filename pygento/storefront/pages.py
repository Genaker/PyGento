"""The pages of the catalog, at the addresses that Magento gives them."""

from typing import Annotated
from urllib.parse import quote
from xml.sax.saxutils import escape

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import PlainTextResponse, RedirectResponse, Response

from pygento.storefront.listing_query import filters_of
from pygento.storefront.view import View
from pygento.storefront.visitor import Visitor

SIZES = (12, 24, 36)
ROBOTS = """User-agent: *
Disallow: /checkout
Disallow: /customer
Disallow: /catalogsearch
Disallow: /api

Sitemap: {base}/sitemap.xml
"""
By = Annotated[Visitor, Depends()]
pages = APIRouter(include_in_schema=False)
# asked last: any other address
anything = APIRouter(include_in_schema=False)


def view_of(request: Request) -> View:
    return request.app.state.view


Show = Annotated[View, Depends(view_of)]


def number(params, name, default):
    value = params.get(name, "")
    return max(int(value), 1) if value.isascii() and value.isdigit() and len(value) < 7 else default


def listing_of(request, by, **what):
    """Magento's parameters: ?p=2&product_list_order=price&product_list_dir=desc&product_list_limit=24&color=49&price=10-20"""
    params = request.query_params
    sort = params.get("product_list_order")
    size = number(params, "product_list_limit", SIZES[0])
    filters = filters_of(params)
    listing = by.shop.catalog.listing(
        by.store,
        filters=filters,
        sort=f"-{sort}" if sort and params.get("product_list_dir") == "desc" else sort,
        page=number(params, "p", 1),
        size=size if size in SIZES else SIZES[0],
        **what,
    )
    if listing.page > max(listing.pages, 1):
        raise HTTPException(404)
    return {
        "listing": listing,
        "sizes": SIZES,
        "chosen": {code: params[code] for code in filters if code in by.shop.magento.search.layers(by.store)},
    }


@pages.get("/")
def home(request: Request, by: By, show: Show):
    return show.page(
        request,
        by,
        "home.html",
        page=by.shop.catalog.home(by.store),
        newest=by.shop.catalog.listing(by.store, size=8, with_filters=False).items,
    )


@pages.get("/catalogsearch/result")
@pages.get("/catalogsearch/result/")
def search(request: Request, by: By, show: Show):
    text = request.query_params.get("q", "").strip()[:128]
    if not text:
        return RedirectResponse("/", 302)
    found = listing_of(request, by, text=text)
    listing = found["listing"]
    meant = by.shop.catalog.by_meaning(text, by.store, without={one.id for one in listing.items}) if listing.page == 1 else None
    return show.page(request, by, "search.html", text=text, meant=meant, **found)


@pages.get("/robots.txt")
def robots(request: Request, show: Show):
    return PlainTextResponse(ROBOTS.format(base=show.base(request)))


@pages.get("/sitemap.xml")
def sitemap(request: Request, by: By, show: Show):
    base = show.base(request)
    urls = "".join(f"<url><loc>{escape(base + quote(path))}</loc></url>" for path in by.shop.catalog.addresses(by.store))
    return Response(
        f'<?xml version="1.0" encoding="UTF-8"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">{urls}</urlset>',
        media_type="application/xml",
    )


@anything.get("/{path:path}")
def any_address(request: Request, by: By, show: Show, path: str):
    if not path.strip("/") or len(path) > 255:
        raise HTTPException(404)
    route = by.shop.catalog.route(quote(path), by.store)
    if not route:
        # a CMS page without an address of its own
        page = by.shop.catalog.page(by.store, path.strip("/"))
        if page:
            return show.page(request, by, "page.html", page=page)
        raise HTTPException(404)
    if route.redirect:
        return RedirectResponse(route.url + (f"?{request.url.query}" if request.url.query else ""), route.redirect)
    if route.type == "product":
        product = by.shop.catalog.product(route.id, by.store)
        if product:
            return show.page(request, by, "product.html", product=product)
    if route.type == "category":
        category = by.shop.catalog.category(route.id, by.store)
        if category:
            return show.page(request, by, "category.html", category=category, **listing_of(request, by, category=category.id))
    if route.type == "cms-page":
        page = by.shop.catalog.page(by.store, id=route.id)
        if page:
            return show.page(request, by, "page.html", page=page)
    raise HTTPException(404)
