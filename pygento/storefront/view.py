import hashlib
from functools import lru_cache
from pathlib import Path
from urllib.parse import urlencode

from fastapi.templating import Jinja2Templates
from jinja2 import ChoiceLoader, Environment, FileSystemLoader

HERE = Path(__file__).parent


class View:
    """The templates. Those of the theme come before ours, so a theme has only what it changes."""

    def __init__(self, shop):
        self.shop = shop
        self.folders = [folder for folder in (Path(shop.settings.theme) if shop.settings.theme else None, HERE) if folder]
        environment = Environment(
            loader=ChoiceLoader([FileSystemLoader(folder / "templates") for folder in self.folders]),
            autoescape=True,
            trim_blocks=True,
            lstrip_blocks=True,
        )
        environment.filters["money"] = self.money
        environment.filters["number"] = lambda value: f"{value:g}"
        environment.globals.update(
            static=lru_cache(self.static),
            has_cart=bool(shop.carts),
            has_login=bool(shop.accounts),
            address=self.address,
            variants_of=self.variants_of,
            magento_url=shop.settings.magento_url,
        )
        self.templates = Jinja2Templates(env=environment)

    def page(self, request, visitor, name, status=200, **values):
        return self.templates.TemplateResponse(
            request,
            name,
            {
                "visitor": visitor,
                "menu": self.shop.catalog.menu(visitor.store),
                "notice": visitor.notice(),
                "shop_name": visitor.setting("general/store_information/name") or visitor.store["group_name"],
                "footer": self.shop.catalog.block("footer_links_block", visitor.store),
                "language": visitor.setting("general/locale/code", "en_US").replace("_", "-"),
                "base": self.base(request),
                **values,
            },
            status_code=status,
            headers={"Cache-Control": "private, no-cache"},
        )

    def part(self, request, visitor, name, **values):
        """A piece of a page, for HTMX"""
        return self.templates.TemplateResponse(request, name, {"visitor": visitor, **values}, headers={"Cache-Control": "no-store"})

    def base(self, request):
        """The address of the shop, without a slash at the end"""
        return self.shop.settings.public_url or str(request.base_url).rstrip("/")

    def money(self, value, currency):
        symbol = self.shop.magento.stores.symbol(currency, self.shop.store())
        return f"{'-' if value < 0 else ''}{symbol}{abs(value):,.2f}"

    def variants_of(self, product):
        """For shop.js: the prices are ready to show"""
        return [
            {
                "sku": one.sku,
                "options": one.options,
                "in_stock": one.in_stock,
                "image": one.image,
                "price": self.money(one.price.final, one.price.currency),
                "was": self.money(one.price.regular, one.price.currency) if one.price.regular > one.price.final else None,
            }
            for one in product.variants
        ]

    def static(self, name):
        """The address changes with the file: browsers keep it for a year"""
        for folder in self.folders:
            file = folder / "static" / name
            if file.is_file():
                return f"/static/{name}?v={hashlib.sha256(file.read_bytes()).hexdigest()[:12]}"
        raise FileNotFoundError(name)

    def address(self, request, **changes):
        """This page with other parameters: a filter more, a filter less, another sort"""
        params = {name: value for name, value in {**request.query_params, "p": None, **changes}.items() if value not in (None, "")}
        return f"{request.url.path}?{urlencode(params, safe=',')}" if params else request.url.path
