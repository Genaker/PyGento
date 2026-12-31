import re

from pygento.errors import NotAnswered, SearchTextNotAnswered
from pygento.feature import plain, uid, unique
from pygento.storefront.content import Content
from pygento.storefront.models import (
    Card,
    Category,
    CmsPage,
    Filter,
    FilterOption,
    Image,
    Listing,
    MenuItem,
    Option,
    OptionValue,
    Price,
    Product,
    Review,
    Route,
    Sort,
    Tier,
    Variant,
)

IN_CARD = {"attributes": {"small_image": {}}, "rating": {}}
ON_PAGE = {
    "attributes": dict.fromkeys(("small_image", "description", "short_description", "meta_title", "meta_description"), {}),
    "rating": {},
    "tiers": {},
    "gallery": {},
    "reviews": {},
    "categories": {},
    "items": IN_CARD,
    "related": IN_CARD,
    "upsell": IN_CARD,
    "variants": {"attributes": {"image": {}}},
}
SOLD_HERE = {"simple", "virtual", "configurable", "grouped"}
VISIBLE = (2, 3, 4)
SORTS = {"name", "price"}
LAST_RESULT = 10000  # the search engine goes no further
COLOR = 1
SUGGESTED = 6


class Catalog:
    """What a visitor sees of the catalog. `store` is the store view with the visitor's customer group."""

    def __init__(self, magento, ai=False):
        self.magento = magento
        self.ai = ai
        self.content = Content(magento)

    # lists

    def category(self, id, store):
        found = self.magento.categories.load([id], store, depth=1, more=("description",)).get(id)
        if not found or not found["is_active"] or not self.magento.categories.is_in(found, store) or id == store["root_category_id"]:
            return None
        urls = self._urls("category", [id, *(one["id"] for one in found["parents"] + found["children"])], store)
        return Category(
            **self._link(found, urls),
            description=self.content.render(found["description"], store),
            meta_title=found["meta_title"],
            meta_description=found["meta_description"],
            breadcrumbs=[self._link(one, urls) for one in found["parents"]],
            children=[self._link(one, urls) for one in found["children"]],
        )

    def listing(self, store, category=None, text=None, filters=None, sort=None, page=1, size=12, with_filters=True):
        """One page of a category or of what is found by a text; without both the newest products.
        A sort or a filter that the shop does not have is left out."""
        text = re.sub(r'["\\]', " ", text)[:128].strip() if text else text
        sorts = self._sorts(store, category, text)
        sort = sort if sort and sort.lstrip("-") in {one.value for one in sorts} else None
        listing = Listing(page=page, size=size, sort=sort or "", sorts=sorts)
        if page * size > LAST_RESULT or text == "":
            return listing
        layers = self.magento.search.layers(store)
        filters = {code: value for code, value in (filters or {}).items() if code in layers}
        categories = [category] if category else []
        try:
            found = self.magento.search.find(
                store, categories, text, filters=filters, sort=sort, page=page, size=size, with_filters=with_filters, category_filter=False
            )
        except SearchTextNotAnswered:
            return listing
        products = self.magento.products.load(found["ids"], store, IN_CARD, found["visibilities"])
        listing.items = self.cards(products, store)
        listing.total = found["total"]
        listing.pages = -(-found["total"] // size)
        listing.filters = [self._filter(one) for one in found["filters"]]
        return listing

    def _sorts(self, store, category, text):
        sorts = [
            Sort(**one) for one in self.magento.search.sorts(store) if one["value"] in SORTS or (one["value"] == "position" and category)
        ]
        return [Sort(value="relevance", label="Relevance"), *sorts] if text else sorts

    def _filter(self, one):
        """A price step of the search engine is "10_20", in an address it is "10-20" """
        options = [
            FilterOption(value=str(option["value"]).replace("_", "-"), label=plain(option["label"]) or "", count=option["count"])
            for option in one["options"]
        ]
        return Filter(code=one["code"], label=one["label"], options=options)

    def menu(self, store):
        """The categories of the menu, two levels, remembered for a minute"""

        def load():
            top = self.magento.categories.load([store["root_category_id"]], store, depth=2)[store["root_category_id"]]
            shown = [one for one in top["children"] if one["in_menu"]]
            urls = self._urls("category", [id for one in shown for id in (one["id"], *(child["id"] for child in one["children"]))], store)
            return [
                MenuItem(**self._link(one, urls), children=[self._link(child, urls) for child in one["children"] if child["in_menu"]])
                for one in shown
            ]

        return self.magento.db.remember(("storefront menu", store["store_id"]), load, 60)

    # products

    def product(self, id, store):
        return next(iter(self._pages(self.magento.products.load([id], store, ON_PAGE, VISIBLE), store)), None)

    def product_by_sku(self, sku, store):
        id = self.magento.products.id_of(sku)
        return self.product(id, store) if id else None

    def by_meaning(self, text, store, size=SUGGESTED, without=()):
        """Products that answer the text by its meaning; None when the shop does not do it."""
        if not self.ai:
            return None
        if not self.magento.meaning.ready(store):
            return []
        ids = [id for id in self.magento.meaning.find(text[:128], store, size + len(without)) if id not in without]
        return self.cards(self.magento.products.load(ids[:size], store, IN_CARD, VISIBLE), store)

    def _suggested(self, ids, store):
        """similar and bought_together: product => cards. They are read from what is learned ahead, a page never waits for it."""
        if not self.ai:
            return {}
        meaning, together = self.magento.meaning, self.magento.bought_together
        found = {
            "similar": meaning.similar(ids, store, SUGGESTED * 2) if meaning.ready(store) else {},
            "bought_together": together.of(ids, store, SUGGESTED * 2) if together.ready(store) else {},
        }
        others = unique(other for by in found.values() for some in by.values() for other in some)
        cards = {card.id: card for card in self.cards(self.magento.products.load(others, store, IN_CARD), store)}
        return {
            name: {id: [cards[other] for other in some if other in cards][:SUGGESTED] for id, some in by.items()}
            for name, by in found.items()
        }

    def cards(self, products, store):
        urls = self._urls("product", [one["id"] for one in products], store)
        return [Card(**self._card(one, urls, store)) for one in products]

    def _pages(self, products, store):
        inside = [other for one in products for part in ("items", "related", "upsell") for other in one.get(part, ())]
        cards = {card.id: card for card in self.cards(list({one["id"]: one for one in inside}.values()), store)}
        urls = self._urls("product", [one["id"] for one in products], store)
        paths = self._urls("category", unique(category["id"] for one in products for category in one["categories"]), store)
        suggested = self._suggested([one["id"] for one in products], store)
        for one in products:
            card = self._card(one, urls, store)
            yield Product(
                **card,
                description=self.content.render(one.get("description"), store),
                short_description=self.content.render(one.get("short_description"), store),
                meta_title=one.get("meta_title"),
                meta_description=one.get("meta_description"),
                can_be_bought=one["type"] in SOLD_HERE and one["in_stock"],
                gallery=[
                    Image(url=self._file(picture["file"], store), label=picture["label"] or one["name"])
                    for picture in one["gallery"]
                    if picture["type"] == "image" and not picture["disabled"]
                ],
                options=[self._option(option) for option in one.get("options", ())],
                variants=[self._variant(variant, store) for variant in one.get("variants", ())],
                items=[cards[item["id"]] for item in one.get("items", ())],
                tiers=[Tier(quantity=tier["quantity"], price=tier["price"]) for tier in one["tiers"]],
                reviews=[Review(**review) for review in one["reviews"]],
                categories=[self._link(category, paths) for category in self._deepest_last(one["categories"])],
                related=[cards[other["id"]] for other in one["related"]],
                upsell=[cards[other["id"]] for other in one["upsell"]],
                **{name: cards.get(one["id"], []) for name, cards in suggested.items()},
            )

    def _deepest_last(self, categories):
        """The last one is where the product is at home: the breadcrumbs lead there"""
        return sorted((category for category in categories if category["is_active"]), key=lambda category: category["level"])

    def _card(self, one, urls, store):
        return {
            "id": one["id"],
            "sku": one["sku"],
            "type": one["type"],
            "name": one["name"] or one["sku"],
            "url": urls.get(one["id"], f"/catalog/product/view/id/{one['id']}"),
            "image": self._picture(one.get("small_image"), store),
            "in_stock": one["in_stock"],
            "price": self._price(one["price"], store),
            "rating": one["rating"],
            "review_count": one["review_count"],
        }

    def _price(self, price, store):
        return Price(
            regular=price["min"]["regular"],
            final=price["min"]["final"],
            highest=price["max"]["final"],
            currency=self.magento.stores.currency(store),
        )

    def _option(self, option):
        return Option(
            code=option["code"],
            label=option["label"],
            values=[
                OptionValue(
                    uid=self._uid(option["attribute_id"], value["id"]),
                    label=value["label"] or "",
                    color=value["swatch"] if value["swatch_type"] == COLOR else None,
                )
                for value in option["values"]
            ],
        )

    def _variant(self, variant, store):
        product = variant["product"]
        return Variant(
            sku=product["sku"],
            options=[self._uid(choice["attribute_id"], choice["value"]) for choice in variant["choice"]],
            price=self._price(product["price"], store),
            in_stock=product["in_stock"],
            image=self._file(product.get("image"), store),
        )

    def _uid(self, attribute, value):
        return uid(f"configurable/{attribute}/{value}")

    def _picture(self, file, store):
        """The small one that Magento made. It makes a missing one when it is asked for."""
        try:
            return self.magento.images.cached(file, store)
        except NotAnswered:
            return self._file(file, store)

    def _file(self, file, store):
        return f"{self.magento.images.base_url(store)}catalog/product{file}" if file and file != "no_selection" else None

    # pages and addresses

    def page(self, store, identifier=None, id=None):
        found = self.magento.cms.page(store, identifier, id)
        return (
            CmsPage(
                identifier=found["identifier"],
                title=found["title"] or "",
                heading=found["content_heading"],
                content=self.content.render(found["content"], store),
                meta_title=found["meta_title"],
                meta_description=found["meta_description"],
            )
            if found
            else None
        )

    def home(self, store):
        """The page that the admin chose as the home page"""
        return self.page(store, str(self.magento.stores.config("web/default/cms_home_page", store, "home")).split("|")[0])

    def block(self, identifier, store):
        """A CMS block as HTML, remembered for a minute"""

        def load():
            block = self.magento.cms.blocks([identifier], store).get(identifier)
            return self.content.render(block["content"], store) if block else ""

        return self.magento.db.remember(("storefront block", identifier, store["store_id"]), load, 60)

    def route(self, url, store):
        plain = re.fullmatch(r"/?catalog/(product|category)/view/id/(\d{1,9})/?", url)
        if plain:
            return Route(type=plain[1], id=int(plain[2]), url=f"/{url.strip('/')}", redirect=0)
        found = self.magento.urls.find(url, store)
        return Route(type=found["type"], id=found["id"], url=self._address(found["path"]), redirect=found["code"]) if found else None

    def addresses(self, store):
        """For the sitemap, remembered for ten minutes"""

        def load():
            top = self.magento.categories.load([store["root_category_id"]], store, depth=10)
            categories = self.magento.urls.of(
                "category", [id for id, one in top.items() if one["is_active"] and id != store["root_category_id"]], store
            )
            products = self.magento.urls.of_products_in_catalog(store, 45000)
            return ["/", *(self._address(path) for path in [*categories.values(), *products])]

        return self.magento.db.remember(("storefront sitemap", store["store_id"]), load, 600)

    def _urls(self, type, ids, store):
        return {id: self._address(path) for id, path in self.magento.urls.of(type, ids, store).items()}

    def _address(self, path):
        # "//host" would be another site
        return path if re.match("https?://", path) else "/" + path.lstrip("/")

    def _link(self, one, urls):
        return {"id": one["id"], "name": one["name"] or "", "url": urls.get(one["id"], f"/catalog/category/view/id/{one['id']}")}
