"""The ways to pay.

A provider is one class; the shop, the checkout and the JSON API stay as they are:

    class MyPay(Payment):
        code = "mypay"                      # of its module in Magento, which takes the money
        hosts = ("https://pay.example",)    # where its page and its scripts are

        def begin(self, cart, return_url, cancel_url):
            return create_session(cart.total, cart.currency, return_url, cancel_url).url

        def data(self, answer):
            return {"mypay": {"session": answer.get("session", "")}}

    app = create_app(Magento.connect(), payments=[*OFFLINE, MyPay()])
"""

from pygento.storefront.magento_api import Refused
from pygento.storefront.models import Method


class Payment:
    """One way to pay. As it is, it needs nothing from the customer."""

    code = ""
    hosts = ()  # other sites that the browser may use
    template = None  # its own fields in the checkout form

    def instructions(self, setting):
        """What the customer has to know; setting("title") is payment/<code>/title of Magento's admin"""
        return ""

    def begin(self, cart, return_url, cancel_url):
        """The provider's page, when the customer has to go there before the order is placed"""
        return None

    def data(self, answer):
        """What Magento's module needs besides the code: from the checkout form, or from the address the customer came back to"""
        return {}


class Free(Payment):
    code = "free"


class CashOnDelivery(Payment):
    code = "cashondelivery"

    def instructions(self, setting):
        return setting("instructions")


class BankTransfer(Payment):
    code = "banktransfer"

    def instructions(self, setting):
        return setting("instructions")


class MoneyOrder(Payment):
    code = "checkmo"

    def instructions(self, setting):
        payable_to, address = setting("payable_to"), setting("mailing_address")
        return "\n".join([*([f"Make it payable to {payable_to}"] if payable_to else []), *([f"Send it to {address}"] if address else [])])


OFFLINE = (Free(), MoneyOrder(), BankTransfer(), CashOnDelivery())


class Payments:
    """Those of the shop that this storefront knows: a method that Magento offers and nobody handles here is not shown."""

    def __init__(self, methods, magento):
        self.methods = {method.code: method for method in methods}
        self.magento = magento

    @property
    def hosts(self):
        return sorted({host for method in self.methods.values() for host in method.hosts})

    def get(self, code):
        if code not in self.methods:
            raise Refused("Choose another way to pay.")
        return self.methods[code]

    def offered(self, rows, store):
        """The methods of a cart, from Magento's [{code, title}]"""

        def setting(code):
            return lambda name: self.magento.stores.config(f"payment/{code}/{name}", store) or ""

        return [
            Method(**row, instructions=self.methods[row["code"]].instructions(setting(row["code"])))
            for row in rows
            if row["code"] in self.methods
        ]
