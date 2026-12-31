"""What the tests put in place of the search engine and of Magento's own GraphQL."""

import re
import time
import uuid
import zlib

from pygento.ai import Meaning
from pygento.customers import encode
from pygento.feature import Feature
from pygento.storefront.magento_api import Refused

KEY = "a-key-only-for-tests"
PRICE = 10
SHIPPING = {
    "carrier_code": "flatrate",
    "method_code": "flatrate",
    "carrier_title": "Flat Rate",
    "method_title": "Fixed",
    "amount": {"value": 5},
}


def token(shop, customer, **claims):
    """A token as Magento signs it: "Bearer ..." """
    now = int(time.time())
    parts = ({"alg": "HS256"}, {"uid": customer, "utypid": 3, "iat": now, "exp": now + 3600, **claims})
    body = ".".join(encode(str(part).replace("'", '"').encode()) for part in parts)
    return f"Bearer {body}.{shop.customers.sign(body)}"


class FakeSearch(Feature):
    """Finds the configurable products of the store, whatever is asked, and no filters"""

    asked = None

    def ask(self, store, body):
        self.asked = body
        rows = self.db.select("SELECT entity_id FROM catalog_product_entity WHERE type_id = 'configurable' ORDER BY entity_id LIMIT 24")
        ids = [row["entity_id"] for row in rows][body["from"] : body["from"] + body["size"]]
        return {
            "hits": {"total": {"value": len(rows)}, "hits": [{"_id": str(id)} for id in ids]},
            "aggregations": {name: {"buckets": [], "value": 0} for name in body.get("aggs", ())},
        }


class FakeMagentoApi:
    """Carts and logins as Magento's GraphQL answers them, kept in memory. Everything costs 10, the delivery 5."""

    def __init__(self, magento):
        self.magento = magento
        self.carts = {}
        self.orders = []
        self.customers = {}  # email => password
        self.asked = []

    def ask(self, query, store, token=None, **variables):
        name = re.match(r"(?:query|mutation)?\s*(?:\([^)]*\))?\s*\{\s*(\w+)", query)[1]
        self.asked.append(name)
        values = variables.get("input") or variables
        return {name: getattr(self, name)(token=token, **values)}

    # carts

    def createGuestCart(self, token):
        return {"cart": {"id": self._new(None)["id"]}}

    def customerCart(self, token):
        own = [cart for cart in self.carts.values() if cart["owner"] == self._customer(token)]
        return self._view(own[0] if own else self._new(self._customer(token)))

    def cart(self, id, token):
        return self._view(self._cart(id, token))

    def mergeCarts(self, id, token):
        guest = self.carts.pop(id, None)
        if not guest:
            raise Refused("No such cart", "graphql-no-such-entity")
        self.customerCart(token)
        own = next(cart for cart in self.carts.values() if cart["owner"] == self._customer(token))
        own["items"] += guest["items"]
        return self._view(own)

    def addProductsToCart(self, id, items, token):
        cart = self._cart(id, token)
        known = {
            row["sku"]
            for row in self.magento.db.select(
                "SELECT sku FROM catalog_product_entity WHERE sku IN :skus", skus=[one["sku"] for one in items]
            )
        }
        unknown = [one["sku"] for one in items if one["sku"] not in known]
        if not unknown:
            cart["items"] += [{"uid": uuid.uuid4().hex, **one} for one in items]
        return {"cart": self._view(cart), "user_errors": [{"message": f'Could not find a product with SKU "{sku}"'} for sku in unknown]}

    def updateCartItems(self, cart_id, cart_items, token):
        cart = self._cart(cart_id, token)
        for change in cart_items:
            item = next((one for one in cart["items"] if one["uid"] == change["cart_item_uid"]), None)
            if not item:
                raise Refused("Could not find cart item")
            item["quantity"] = change["quantity"]
        cart["items"] = [one for one in cart["items"] if one["quantity"]]
        return {"cart": self._view(cart)}

    def applyCouponToCart(self, cart_id, coupon_code, token):
        if coupon_code != "HALF":
            raise Refused("The coupon code isn't valid. Verify the code and try again.")
        return self._set(cart_id, token, coupon=coupon_code)

    def removeCouponFromCart(self, cart_id, token):
        return self._set(cart_id, token, coupon=None)

    def setGuestEmailOnCart(self, cart_id, email, token):
        return self._set(cart_id, token, email=email)

    def setShippingAddressesOnCart(self, cart_id, shipping_addresses, token):
        return self._set(cart_id, token, address=shipping_addresses[0]["address"])

    def setBillingAddressOnCart(self, cart_id, billing_address, token):
        return {"cart": self._view(self._cart(cart_id, token))}

    def setShippingMethodsOnCart(self, cart_id, shipping_methods, token):
        if shipping_methods[0]["carrier_code"] != "flatrate":
            raise Refused("Carrier with such method not found")
        return self._set(cart_id, token, shipping=SHIPPING)

    def setPaymentMethodOnCart(self, cart_id, payment_method, token):
        return self._set(cart_id, token, payment=payment_method)

    def placeOrder(self, id, token):
        cart = self._cart(id, token)
        if not cart["payment"]:
            return {"orderV2": None, "errors": [{"message": "Enter a valid payment method and try again."}]}
        self.orders.append(self.carts.pop(id))
        return {"orderV2": {"number": f"{len(self.orders):09}"}, "errors": None}

    def countries(self, token):
        return [
            {"id": "US", "full_name_locale": "United States", "available_regions": [{"id": 57, "name": "Texas"}]},
            {"id": "AD", "full_name_locale": "Andorra", "available_regions": None},
        ]

    # customers

    def createCustomerV2(self, token, email, password, **names):
        if email in self.customers:
            raise Refused("A customer with the same email address already exists.", "graphql-already-exists")
        self.customers[email] = password
        return {"customer": {"email": email}}

    def generateCustomerToken(self, email, password, token):
        if self.customers.get(email) != password:
            raise Refused("The account sign-in was incorrect.", "graphql-authentication")
        row = self.magento.db.one("SELECT entity_id FROM customer_entity WHERE is_active = 1 ORDER BY entity_id LIMIT 1")
        return {"token": globals()["token"](self.magento, row["entity_id"]).removeprefix("Bearer ")}

    def revokeCustomerToken(self, token):
        return {"result": True}

    def customer(self, token):
        orders = [
            {
                "number": f"{number:09}",
                "order_date": "2026-12-31 10:00:00",
                "status": "Pending",
                "total": {"grand_total": {"value": self._total(order), "currency": "USD"}},
                "items": [
                    {"product_name": one["sku"], "product_sku": one["sku"], "quantity_ordered": one["quantity"]} for one in order["items"]
                ],
            }
            for number, order in enumerate(self.orders, 1)
            if order["owner"] == self._customer(token)
        ]
        return {"firstname": "Veronica", "lastname": "Costello", "email": "roni_cost@example.com", "orders": {"items": orders}}

    # inside

    def _new(self, owner):
        cart = {
            "id": uuid.uuid4().hex,
            "owner": owner,
            "items": [],
            "email": None,
            "address": None,
            "shipping": None,
            "coupon": None,
            "payment": None,
        }
        self.carts[cart["id"]] = cart
        return cart

    def _customer(self, token):
        if not token:
            raise Refused("The current customer isn't authorized.", "graphql-authorization")
        return token

    def _cart(self, id, token):
        cart = self.carts.get(id)
        if not cart:
            raise Refused(f'Could not find a cart with ID "{id}"', "graphql-no-such-entity")
        if cart["owner"] != token:
            raise Refused("The current user cannot perform operations on this cart", "graphql-authorization")
        return cart

    def _set(self, id, token, **values):
        cart = self._cart(id, token)
        cart.update(values)
        return {"cart": self._view(cart)}

    def _total(self, cart):
        goods = sum(one["quantity"] for one in cart["items"]) * PRICE
        return goods * (0.5 if cart["coupon"] else 1) + (5 if cart["shipping"] else 0)

    def _view(self, cart):
        goods = sum(one["quantity"] for one in cart["items"]) * PRICE
        one = cart["address"]
        address = one and {
            **{name: one[name] for name in ("firstname", "lastname", "street", "city", "postcode", "telephone")},
            "country": {"code": one["country_code"]},
            "region": {"region_id": one.get("region_id"), "label": one.get("region")},
        }
        return {
            "id": cart["id"],
            "email": cart["email"],
            "is_virtual": False,
            "total_quantity": sum(one["quantity"] for one in cart["items"]),
            "applied_coupons": [{"code": cart["coupon"]}] if cart["coupon"] else None,
            "itemsV2": {"items": [self._item(one) for one in cart["items"]]},
            "prices": {
                "subtotal_excluding_tax": {"value": goods},
                "grand_total": {"value": self._total(cart), "currency": "USD"},
                "applied_taxes": [],
                "discounts": [{"label": "Half", "amount": {"value": goods / 2}}] if cart["coupon"] else None,
            },
            "billing_address": address,
            "shipping_addresses": [
                {**address, "available_shipping_methods": [{**SHIPPING, "available": True}], "selected_shipping_method": cart["shipping"]}
            ]
            if address
            else [],
            "available_payment_methods": [
                {"code": "checkmo", "title": "Check / Money order"},
                {"code": "unknown_gateway", "title": "A gateway"},
                {"code": "testpay", "title": "Test Pay"},
            ],
        }

    def _item(self, one):
        return {
            "uid": one["uid"],
            "quantity": one["quantity"],
            "errors": None,
            "prices": {"price": {"value": PRICE}, "row_total": {"value": PRICE * one["quantity"]}},
            "product": {"sku": one["sku"], "name": one["sku"], "url_key": one["sku"].lower(), "url_suffix": ".html", "small_image": None},
            "configurable_options": [{"option_label": "Chosen", "value_label": str(len(one["selected_options"]))}]
            if one["selected_options"]
            else None,
        }


class FakeMeaning(Meaning):
    """Texts are close when they share words: no model is needed"""

    least = 0.2
    question = ""
    embedded = 0

    def embed(self, texts):
        import numpy

        self.embedded += len(texts)
        rows = numpy.zeros((len(texts), 4096), dtype=numpy.float32)
        for row, text in enumerate(texts):
            for word in re.findall(r"[a-z]{3,}", text.lower()):
                rows[row, zlib.crc32(word.encode()) % 4096] += 1
        return rows / numpy.maximum(numpy.linalg.norm(rows, axis=1, keepdims=True), 1e-9)
