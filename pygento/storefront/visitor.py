from fastapi import HTTPException, Request

from pygento.errors import NotAnswered
from pygento.storefront.magento_api import Refused
from pygento.storefront.shop import Shop


class Visitor:
    """The person at the browser. The cart and the login are in the signed session cookie."""

    def __init__(self, request: Request):
        self.shop: Shop = request.app.state.shop
        self.session = request.session
        self.store = self._store()

    def _store(self):
        """The store view, with the customer group of the one who is logged in"""
        store = self.shop.store()
        if not store:
            raise RuntimeError("STOREFRONT_STORE is not a store view of this shop")
        if not self.token:
            return store
        try:
            return self.shop.magento.customers.store_for(store, f"Bearer {self.token}")
        except NotAnswered:  # the token is too old, or was revoked in Magento
            self.session.clear()
            return store

    @property
    def token(self):
        return self.session.get("token")

    @property
    def cart_id(self):
        return self.session.get("cart")

    @property
    def quantity(self):
        """The number at the cart icon, without a request to Magento"""
        return self.session.get("quantity", 0)

    @property
    def carts(self):
        if not self.shop.carts:
            raise HTTPException(404)
        return self.shop.carts

    @property
    def accounts(self):
        if not self.shop.accounts:
            raise HTTPException(404)
        return self.shop.accounts

    def setting(self, path, default=None):
        return self.shop.magento.stores.config(path, self.store, default)

    def say(self, text, kind="error"):
        """A message for the next page"""
        self.session["notice"] = {"text": text, "kind": kind}

    def notice(self):
        return self.session.pop("notice", None)

    def cart(self):
        """The cart, or None when there is none or it was already ordered"""
        if not self.cart_id:
            return None
        try:
            return self.keep(self.carts.get(self.cart_id, self))
        except Refused as refused:
            if not refused.is_gone:
                raise
            return self.keep(None)

    def keep(self, cart):
        """Remembers which cart is the visitor's"""
        self.session.pop("cart", None)
        self.session.pop("quantity", None)
        if cart:
            self.session.update(cart=cart.id, quantity=int(cart.quantity))
        return cart

    def add(self, items):
        """Into the cart; into a new one when there is none any more"""
        cart = self.cart()
        id = cart.id if cart else self.carts.create(self)
        return self.keep(self.carts.add(id, items, self))

    def login(self, login):
        token = self.accounts.login(login, self.store)
        guest_cart = self.cart_id
        self.session.clear()  # nothing of the guest stays in the session of the customer
        self.session["token"] = token
        self.store = self._store()
        try:
            self.keep(self.carts.merge(guest_cart, self) if guest_cart else self.carts.of_customer(self))
        except Refused:  # the guest's cart is gone or cannot be merged
            self.keep(self.carts.of_customer(self))

    def logout(self):
        try:
            if self.token:
                self.accounts.logout(self)
        finally:
            self.session.clear()
