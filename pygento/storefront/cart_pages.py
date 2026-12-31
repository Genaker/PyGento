"""The cart. The forms work without JavaScript, HTMX only saves loading the whole page."""

from fastapi import APIRouter, Request

from pygento.storefront.forms import Form, go, is_htmx, read
from pygento.storefront.magento_api import Refused
from pygento.storefront.models import Coupon, NewItem, Quantity
from pygento.storefront.pages import By, Show

CART = "/checkout/cart"
OF_GROUP = "quantity_"
OPTION = "option_"
cart_pages = APIRouter(include_in_schema=False)


@cart_pages.get(CART)
@cart_pages.get(CART + "/")
def cart(request: Request, by: By, show: Show):
    return show.page(request, by, "cart.html", cart=by.cart())


@cart_pages.post(CART)
def add(request: Request, by: By, show: Show, form: Form):
    try:
        by.add(items_of(form))
        message = {"text": "Added to your cart.", "kind": "good"}
    except Refused as refused:
        message = {"text": str(refused), "kind": "error"}
    if is_htmx(request):
        return show.part(request, by, "parts/cart_link.html", message=message)
    by.say(**message)
    return go(CART)


def items_of(form):
    """One product with its options, or several of a group: quantity_<sku>"""
    if "is_group" not in form:
        return [read(NewItem, form, options=[value for name, value in form.items() if name.startswith(OPTION)])]
    wanted = {name.removeprefix(OF_GROUP): value for name, value in form.items() if name.startswith(OF_GROUP) and value not in ("", "0")}
    if not wanted:
        raise Refused("Choose how many.")
    return [read(NewItem, {"sku": sku, "quantity": quantity}) for sku, quantity in wanted.items()]


@cart_pages.post(CART + "/item")
def change_item(by: By, form: Form):
    return change(by, lambda: by.carts.update(by.cart_id, form.get("uid", ""), read(Quantity, form).quantity, by))


@cart_pages.post(CART + "/coupon")
def coupon(by: By, form: Form):
    if "remove" in form:
        return change(by, lambda: by.carts.remove_coupon(by.cart_id, by))
    return change(by, lambda: by.carts.add_coupon(by.cart_id, read(Coupon, form).code, by))


def change(by, action):
    if by.cart_id:
        try:
            by.keep(action())
        except Refused as refused:
            by.say(str(refused))
    return go(CART)
