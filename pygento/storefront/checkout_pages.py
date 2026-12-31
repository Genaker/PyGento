"""The checkout: the address, then delivery and payment, then the order."""

from fastapi import APIRouter, Request

from pygento.storefront.cart_pages import CART
from pygento.storefront.forms import Form, go, is_htmx, read
from pygento.storefront.magento_api import MagentoDown, Refused
from pygento.storefront.models import Address, Delivery, ShippingChoice
from pygento.storefront.pages import By, Show

CHECKOUT = "/checkout"
PAYMENT = "/checkout/payment"
SUCCESS = "/checkout/success"
RETURN = "/checkout/return"
checkout_pages = APIRouter(include_in_schema=False)


def cart_to_order(by):
    """The cart, when it can be ordered"""
    cart = by.cart()
    if cart and cart.problem:
        by.say(cart.problem)
    return cart if cart and cart.items and not cart.problem else None


# the address


@checkout_pages.get(CHECKOUT)
@checkout_pages.get(CHECKOUT + "/")
def address(request: Request, by: By, show: Show):
    cart = cart_to_order(by)
    if not cart:
        return go(CART)
    known = cart.address.model_dump() if cart.address else {"country": by.setting("general/country/default", "US")}
    return address_page(request, by, show, cart, {"email": cart.email, **known})


@checkout_pages.post(CHECKOUT)
def deliver(request: Request, by: By, show: Show, form: Form):
    cart = cart_to_order(by)
    if not cart:
        return go(CART)
    try:
        delivery = read(Delivery, {} if by.token else form, address=read(Address, form))
        by.keep(by.carts.deliver(cart.id, delivery, by))
    except Refused as refused:
        by.say(str(refused))
        return address_page(request, by, show, cart, form, 422)
    return go(PAYMENT)


def address_page(request, by, show, cart, form, status=200):
    return show.page(request, by, "checkout.html", status, cart=cart, form=form, countries=by.carts.countries(by.store))


@checkout_pages.get(CHECKOUT + "/regions")
def regions(request: Request, by: By, show: Show, country: str = ""):
    return show.part(request, by, "parts/regions.html", countries=by.carts.countries(by.store), form={"country": country})


# delivery and payment


@checkout_pages.get(PAYMENT)
def payment(request: Request, by: By, show: Show):
    cart = cart_to_order(by)
    if not cart:
        return go(CART)
    if not cart.address:
        return go(CHECKOUT)
    if not cart.is_virtual and not cart.shipping_methods:
        by.say("We cannot deliver to this address.")
        return go(CHECKOUT)
    return show.page(request, by, "payment.html", cart=cart, payments=by.shop.payments)


@checkout_pages.post(CHECKOUT + "/shipping")
def ship(request: Request, by: By, show: Show, form: Form):
    """Another way of delivery changes the total"""
    if not by.cart_id:
        return go(CART)
    cart = by.keep(by.carts.ship(by.cart_id, shipping_of(form), by))
    return show.part(request, by, "parts/totals.html", cart=cart) if is_htmx(request) else go(PAYMENT)


def shipping_of(form):
    return read(ShippingChoice, {"code": form.get("shipping", "")}).code


# the order


@checkout_pages.post(CHECKOUT + "/order")
def order(request: Request, by: By, show: Show, form: Form):
    if not by.cart_id:  # the button was pressed twice
        return go(SUCCESS if by.session.get("order") else CART)
    try:
        cart = by.carts.get(by.cart_id, by)
        if not cart.is_virtual and (not cart.shipping or cart.shipping.code != form.get("shipping")):
            cart = by.carts.ship(cart.id, shipping_of(form), by)
        code, total = form.get("payment", ""), form.get("total", "")
        check_total(cart, total)
        base = show.base(request)
        page = by.shop.payments.get(code).begin(cart, base + RETURN, base + PAYMENT)
        if page:
            by.session["paying"] = {"code": code, "total": total}
            return go(page)
        return place(by, code, total, form)
    except Refused as refused:
        by.say(str(refused))
        return go(PAYMENT)


@checkout_pages.get(RETURN)
def come_back(request: Request, by: By):
    """From the page of the payment provider"""
    paying = by.session.pop("paying", None)
    if not paying or not by.cart_id:
        return go(SUCCESS if by.session.get("order") else CART)
    try:
        return place(by, paying["code"], paying["total"], dict(request.query_params))
    except Refused as refused:
        by.say(str(refused))
        return go(PAYMENT)


def place(by, code, total, answer):
    """Orders the cart for the total that the customer has seen, not for another one"""
    try:
        check_total(by.carts.pay(by.cart_id, code, answer, by), total)
        number = by.carts.place(by.cart_id, by).number
    except MagentoDown:
        by.say("The shop did not answer in time. The order may have been placed: look in your e-mail before you try again.")
        return go(CART)
    by.keep(None)
    by.session["order"] = number
    return go(SUCCESS)


def check_total(cart, total):
    if f"{cart.total:.2f}" != total:
        raise Refused(f"The total is now {cart.total:.2f} {cart.currency}. Check it and place the order again.")


@checkout_pages.get(SUCCESS)
def success(request: Request, by: By, show: Show):
    number = by.session.get("order")
    return show.page(request, by, "success.html", number=number) if number else go(CART)
