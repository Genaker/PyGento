from pygento.storefront.models import Customer, OrderLine, PlacedOrder

LOGIN = "mutation($email: String!, $password: String!) { generateCustomerToken(email: $email, password: $password) { token } }"
REGISTER = "mutation($input: CustomerCreateInput!) { createCustomerV2(input: $input) { customer { email } } }"
CUSTOMER = """{ customer {
  firstname lastname email
  orders(pageSize: 20, sort: {sort_field: CREATED_AT, sort_direction: DESC}) { items {
    number order_date status total { grand_total { value currency } }
    items { product_name product_sku quantity_ordered }
  } }
} }"""


class Accounts:
    """Logins and customers of Magento: it counts the wrong passwords and sends the letters."""

    def __init__(self, api):
        self.api = api

    def login(self, login, store):
        """The token of the customer"""
        return self.api.ask(LOGIN, store, email=login.email, password=login.password)["generateCustomerToken"]["token"]

    def register(self, customer, store):
        self.api.ask(REGISTER, store, input=customer.model_dump())

    def logout(self, who):
        self.api.ask("mutation { revokeCustomerToken { result } }", who.store, who.token)

    def get(self, who):
        found = self.api.ask(CUSTOMER, who.store, who.token)["customer"]
        orders = [self._order(one) for one in found["orders"]["items"]]
        return Customer(firstname=found["firstname"], lastname=found["lastname"], email=found["email"], orders=orders)

    def _order(self, one):
        total = one["total"]["grand_total"]
        lines = [
            OrderLine(name=line["product_name"] or "", sku=line["product_sku"], quantity=line["quantity_ordered"])
            for line in one["items"] or ()
        ]
        return PlacedOrder(
            number=one["number"],
            date=one["order_date"],
            status=one["status"],
            total=total["value"],
            currency=total["currency"],
            items=lines,
        )
