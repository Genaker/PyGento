"""The JSON API. It keeps nothing between requests: the cart is in the address, the customer in `Authorization: Bearer`."""

from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, Path, Query, Request

from pygento.errors import NotAnswered
from pygento.storefront.listing_query import filters_of
from pygento.storefront.models import (
    Card,
    Cart,
    Category,
    CmsPage,
    Country,
    Coupon,
    Customer,
    Delivery,
    Listing,
    Login,
    MenuItem,
    NewCustomer,
    NewItem,
    Order,
    PaymentChoice,
    Product,
    Quantity,
    Route,
    ShippingChoice,
    Token,
)
from pygento.storefront.shop import Shop


class Caller:
    def __init__(
        self,
        request: Request,
        store: Annotated[str | None, Header(description="Code of the store view")] = None,
        authorization: Annotated[str | None, Header(description="Bearer and the token of a customer")] = None,
    ):
        self.shop: Shop = request.app.state.shop
        found = self.shop.store(store)
        if not found:
            raise HTTPException(404, "There is no such store view")
        try:
            self.store = self.shop.magento.customers.store_for(found, authorization)
        except NotAnswered:
            raise HTTPException(401, "The token is wrong or too old", {"WWW-Authenticate": "Bearer"}) from None
        self.token = authorization.partition(" ")[2].strip() if authorization else None

    @property
    def catalog(self):
        return self.shop.catalog

    @property
    def carts(self):
        if not self.shop.carts:
            raise HTTPException(501, "This shop has no cart: MAGENTO_URL is not set")
        return self.shop.carts

    @property
    def accounts(self):
        if not self.shop.accounts:
            raise HTTPException(501, "This shop has no logins: MAGENTO_URL or MAGENTO_CRYPT_KEY is not set")
        return self.shop.accounts


By = Annotated[Caller, Depends()]
CartId = Annotated[str, Path(pattern="^[A-Za-z0-9]{32}$")]
api = APIRouter(prefix="/api")


def found(one):
    if one is None:
        raise HTTPException(404, "Not found")
    return one


# catalog


@api.get("/menu", tags=["catalog"])
def menu(by: By) -> list[MenuItem]:
    return by.catalog.menu(by.store)


@api.get("/categories/{id}", tags=["catalog"])
def category(by: By, id: int) -> Category:
    return found(by.catalog.category(id, by.store))


@api.get("/products", tags=["catalog"])
def products(
    by: By,
    request: Request,
    category: int | None = None,
    q: Annotated[str | None, Query(max_length=128)] = None,
    sort: Annotated[str | None, Query(description="One of `sorts`; `-price` is from the largest")] = None,
    page: Annotated[int, Query(ge=1)] = 1,
    size: Annotated[int, Query(ge=1, le=100)] = 12,
    facets: Annotated[bool, Query(description="Count the products of every filter")] = True,
) -> Listing:
    """A category, a search, or the newest products. The other parameters are filters: `color=49`, `color=49,50`, `price=10-20`."""
    if category is not None:
        found(by.catalog.category(category, by.store))
    others = {
        code: value for code, value in request.query_params.items() if code not in ("category", "q", "sort", "page", "size", "facets")
    }
    return by.catalog.listing(by.store, category, q, filters_of(others), sort, page, size, facets)


@api.get("/meaning", tags=["catalog"])
def meaning(by: By, q: Annotated[str, Query(min_length=1, max_length=128)], size: Annotated[int, Query(ge=1, le=24)] = 12) -> list[Card]:
    """Products by the meaning of a text: "something warm for running in winter". Needs STOREFRONT_AI=1."""
    return found(by.catalog.by_meaning(q, by.store, size))


@api.get("/products/{sku:path}", tags=["catalog"])
def product(by: By, sku: str) -> Product:
    return found(by.catalog.product_by_sku(sku, by.store))


@api.get("/pages/{identifier}", tags=["catalog"])
def page(by: By, identifier: str) -> CmsPage:
    return found(by.catalog.page(by.store, identifier))


@api.get("/route", tags=["catalog"])
def route(by: By, url: Annotated[str, Query(max_length=2000)]) -> Route:
    """What is at an address of the shop"""
    return found(by.catalog.route(url, by.store))


# cart


@api.get("/countries", tags=["cart"])
def countries(by: By) -> list[Country]:
    return by.carts.countries(by.store)


@api.post("/carts", status_code=201, tags=["cart"])
def create_cart(by: By) -> Cart:
    """A new cart of a guest, or the cart of the customer"""
    return by.carts.get(by.carts.create(by), by)


@api.get("/carts/{id}", tags=["cart"])
def cart(by: By, id: CartId) -> Cart:
    return by.carts.get(id, by)


@api.post("/carts/{id}/items", tags=["cart"])
def add_items(by: By, id: CartId, items: list[NewItem]) -> Cart:
    if not 1 <= len(items) <= 100:
        raise HTTPException(422, "Send from 1 to 100 items")
    return by.carts.add(id, items, by)


@api.patch("/carts/{id}/items/{uid}", tags=["cart"])
def change_item(by: By, id: CartId, uid: str, change: Quantity) -> Cart:
    return by.carts.update(id, uid, change.quantity, by)


@api.delete("/carts/{id}/items/{uid}", tags=["cart"])
def remove_item(by: By, id: CartId, uid: str) -> Cart:
    return by.carts.update(id, uid, 0, by)


@api.put("/carts/{id}/coupon", tags=["cart"])
def add_coupon(by: By, id: CartId, coupon: Coupon) -> Cart:
    return by.carts.add_coupon(id, coupon.code, by)


@api.delete("/carts/{id}/coupon", tags=["cart"])
def remove_coupon(by: By, id: CartId) -> Cart:
    return by.carts.remove_coupon(id, by)


@api.put("/carts/{id}/delivery", tags=["cart"])
def deliver(by: By, id: CartId, delivery: Delivery) -> Cart:
    """The address of the order. The cart then has `shipping_methods` and `payment_methods`"""
    return by.carts.deliver(id, delivery, by)


@api.put("/carts/{id}/shipping", tags=["cart"])
def ship(by: By, id: CartId, choice: ShippingChoice) -> Cart:
    return by.carts.ship(id, choice.code, by)


@api.put("/carts/{id}/payment", tags=["cart"])
def pay(by: By, id: CartId, choice: PaymentChoice) -> Cart:
    return by.carts.pay(id, choice.code, choice.data, by)


@api.post("/carts/{id}/order", status_code=201, tags=["cart"])
def place(by: By, id: CartId) -> Order:
    return by.carts.place(id, by)


@api.post("/carts/{id}/merge", tags=["cart"])
def merge(by: By, id: CartId) -> Cart:
    """The cart of a guest into the cart of the customer who logged in"""
    if not by.token:
        raise HTTPException(401, "Log in first", {"WWW-Authenticate": "Bearer"})
    return by.carts.merge(id, by)


# customers


@api.post("/customers", status_code=201, tags=["customers"])
def register(by: By, customer: NewCustomer) -> None:
    by.accounts.register(customer, by.store)


@api.post("/customers/token", tags=["customers"])
def login(by: By, login: Login) -> Token:
    return Token(token=by.accounts.login(login, by.store))


@api.get("/customers/me", tags=["customers"])
def me(by: By) -> Customer:
    if not by.token:
        raise HTTPException(401, "Log in first", {"WWW-Authenticate": "Bearer"})
    return by.accounts.get(by)
