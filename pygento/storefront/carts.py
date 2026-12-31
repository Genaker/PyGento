from pygento.storefront.magento_api import MagentoDown, Refused
from pygento.storefront.models import Address, Amount, Cart, CartItem, Country, Method, Order

CART = """
fragment CART on Cart {
  id email is_virtual total_quantity applied_coupons { code }
  itemsV2(pageSize: 500) { items {
    uid quantity errors { message } prices { price { value } row_total { value } }
    product { sku name url_key url_suffix small_image { url } }
    ... on ConfigurableCartItem { configurable_options { option_label value_label } }
  } }
  prices {
    subtotal_excluding_tax { value } grand_total { value currency }
    applied_taxes { label amount { value } } discounts { label amount { value } }
  }
  billing_address { ...ADDRESS }
  shipping_addresses {
    ...ADDRESS
    available_shipping_methods { carrier_code method_code carrier_title method_title available amount { value } }
    selected_shipping_method { carrier_code method_code carrier_title method_title amount { value } }
  }
  available_payment_methods { code title }
}
fragment ADDRESS on CartAddressInterface {
  firstname lastname street city postcode telephone country { code } region { region_id label }
}"""
GET = "query($id: String!) { cart(cart_id: $id) { ...CART } }"
MERGE = "mutation($id: String!) { mergeCarts(source_cart_id: $id) { ...CART } }"
ADD = """mutation($id: String!, $items: [CartItemInput!]!) {
  addProductsToCart(cartId: $id, cartItems: $items) { cart { ...CART } user_errors { message } }
}"""
PLACE = "mutation($id: String!) { placeOrder(input: {cart_id: $id}) { orderV2 { number } errors { message } } }"
COUNTRIES = "{ countries { id full_name_locale available_regions { id name } } }"


class Carts:
    """Magento's carts. Every change gives the cart after it, with the totals that Magento worked out.

    `who` is the one who asks: anything with `store` and `token`, the token of a customer or None for a guest.
    """

    def __init__(self, api, db, payments):
        self.api = api
        self.db = db
        self.payments = payments

    def create(self, who):
        """The id of a new cart of a guest, or of the customer's cart"""
        if who.token:
            return self.of_customer(who).id
        return self._ask("mutation { createGuestCart { cart { id } } }", who)["createGuestCart"]["cart"]["id"]

    def of_customer(self, who):
        return self._cart(self._ask("{ customerCart { ...CART } }" + CART, who)["customerCart"], who)

    def get(self, id, who):
        return self._cart(self._ask(GET + CART, who, id=id)["cart"], who)

    def merge(self, id, who):
        """The guest's cart into the one of the customer"""
        return self._cart(self._ask(MERGE + CART, who, id=id)["mergeCarts"], who)

    def add(self, id, items, who):
        items = [{"sku": one.sku, "quantity": one.quantity, "selected_options": one.options} for one in items]
        result = self._ask(ADD + CART, who, id=id, items=items)["addProductsToCart"]
        if result["user_errors"]:
            raise Refused(result["user_errors"][0]["message"])
        return self._cart(result["cart"], who)

    def update(self, id, uid, quantity, who):
        """Quantity 0 removes the item"""
        return self._change("updateCartItems", id, who, cart_items=[{"cart_item_uid": uid, "quantity": quantity}])

    def add_coupon(self, id, code, who):
        return self._change("applyCouponToCart", id, who, coupon_code=code)

    def remove_coupon(self, id, who):
        return self._change("removeCouponFromCart", id, who)

    def deliver(self, id, delivery, who):
        """The address, and the cheapest way to send the order there when none is chosen yet"""
        address = self._address_input(delivery.address)
        if not who.token:
            if not delivery.email:
                raise Refused("Enter your e-mail address.")
            self._change("setGuestEmailOnCart", id, who, email=delivery.email)
        if self.get(id, who).is_virtual:
            return self._change("setBillingAddressOnCart", id, who, billing_address={"address": address})
        self._change("setShippingAddressesOnCart", id, who, shipping_addresses=[{"address": address}])
        cart = self._change("setBillingAddressOnCart", id, who, billing_address={"same_as_shipping": True})
        if cart.shipping or not cart.shipping_methods:
            return cart
        return self.ship(id, min(cart.shipping_methods, key=lambda method: method.amount).code, who)

    def ship(self, id, code, who):
        carrier, method = code.split("/", 1)
        return self._change("setShippingMethodsOnCart", id, who, shipping_methods=[{"carrier_code": carrier, "method_code": method}])

    def pay(self, id, code, answer, who):
        """`answer`: what the customer or the payment provider has sent"""
        method = {"code": code, **self.payments.get(code).data(answer)}
        return self._change("setPaymentMethodOnCart", id, who, payment_method=method)

    def place(self, id, who):
        result = self._ask(PLACE, who, id=id)["placeOrder"]
        if result["errors"]:
            raise Refused(result["errors"][0]["message"])
        if not result["orderV2"]:
            raise MagentoDown("an order without a number")
        return Order(number=result["orderV2"]["number"])

    def countries(self, store):
        """Where the shop sells to, by name, remembered for an hour"""

        def load():
            rows = self.api.ask(COUNTRIES, store)["countries"]
            countries = [Country(id=row["id"], name=row["full_name_locale"], regions=row["available_regions"] or []) for row in rows]
            return sorted((country for country in countries if country.name), key=lambda country: country.name)

        return self.db.remember(("storefront countries", store["store_id"]), load, 3600)

    def _ask(self, query, who, **variables):
        return self.api.ask(query, who.store, who.token, **variables)

    def _change(self, name, id, who, **values):
        """A mutation of Magento that takes {cart_id, ...} and gives the cart; its input type is named after it"""
        type = f"{name[0].upper()}{name[1:]}Input"
        query = f"mutation($input: {type}!) {{ {name}(input: $input) {{ cart {{ ...CART }} }} }}" + CART
        return self._cart(self._ask(query, who, input={"cart_id": id, **values})[name]["cart"], who)

    def _cart(self, cart, who):
        prices = cart["prices"]
        shipping = next(iter(cart["shipping_addresses"]), None) or {}
        chosen = shipping.get("selected_shipping_method")
        return Cart(
            id=cart["id"],
            email=cart["email"],
            is_virtual=cart["is_virtual"],
            quantity=cart["total_quantity"],
            items=[self._item(one) for one in cart["itemsV2"]["items"] if one],
            coupons=[one["code"] for one in cart["applied_coupons"] or ()],
            subtotal=prices["subtotal_excluding_tax"]["value"] or 0,
            discounts=self._amounts(prices["discounts"]),
            taxes=self._amounts(prices["applied_taxes"]),
            total=prices["grand_total"]["value"] or 0,
            currency=prices["grand_total"]["currency"],
            address=self._address(shipping or cart["billing_address"]),
            shipping_methods=[self._method(one) for one in shipping.get("available_shipping_methods") or () if self._can_ship(one)],
            shipping=self._method(chosen) if chosen else None,
            payment_methods=self.payments.offered(cart["available_payment_methods"] or (), who.store),
        )

    def _item(self, one):
        product = one["product"]
        return CartItem(
            uid=one["uid"],
            sku=product["sku"],
            name=product["name"],
            url=f"/{product['url_key']}{product['url_suffix'] or ''}",
            image=(product["small_image"] or {}).get("url"),
            options=[f"{option['option_label']}: {option['value_label']}" for option in one.get("configurable_options") or ()],
            quantity=one["quantity"],
            price=one["prices"]["price"]["value"],
            total=one["prices"]["row_total"]["value"],
            problem=next((error["message"] for error in one["errors"] or ()), None),
        )

    def _amounts(self, rows):
        return [Amount(label=row["label"], amount=row["amount"]["value"]) for row in rows or ()]

    def _can_ship(self, method):
        return method["available"] and method["method_code"]

    def _method(self, one):
        title = " - ".join(filter(None, (one["carrier_title"], one["method_title"])))
        return Method(code=f"{one['carrier_code']}/{one['method_code']}", title=title, amount=one["amount"]["value"])

    def _address_input(self, one):
        region = {"region_id": one.region_id} if one.region_id else {"region": one.region} if one.region else {}
        return {
            "firstname": one.firstname,
            "lastname": one.lastname,
            "street": [one.street],
            "city": one.city,
            "postcode": one.postcode,
            "telephone": one.telephone,
            "country_code": one.country,
            "save_in_address_book": False,
            **region,
        }

    def _address(self, one):
        """None until every field is there: the cart of a customer can have half an address"""
        needed = ("firstname", "lastname", "street", "city", "telephone", "country")
        if not one or not all(one[name] for name in needed):
            return None
        region = one["region"] or {}
        return Address(
            firstname=one["firstname"],
            lastname=one["lastname"],
            street=", ".join(filter(None, one["street"])),
            city=one["city"],
            postcode=one["postcode"] or "",
            telephone=one["telephone"],
            country=one["country"]["code"],
            region_id=region.get("region_id") or None,
            region=region.get("label") or "",
        )
