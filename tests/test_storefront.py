"""The shop without a search server and without Magento: pages, the JSON API, cart, checkout, login and payments."""

import json
import re

import pytest
from fakes import KEY, FakeMagentoApi, FakeSearch, token
from fastapi.testclient import TestClient

from pygento import Magento
from pygento.storefront.app import create_app
from pygento.storefront.content import Content
from pygento.storefront.listing_query import filters_of
from pygento.storefront.magento_api import MagentoApi, MagentoDown, Refused
from pygento.storefront.payments import OFFLINE, Payment
from pygento.storefront.settings import Settings

SETTINGS = Settings(magento_url="http://magento.test", secret="s" * 32, secure_cookie=False)
OWN = {"sec-fetch-site": "same-origin"}
ADDRESS = {
    "firstname": "Ann",
    "lastname": "Bee",
    "street": "1 Main",
    "city": "Austin",
    "postcode": "78701",
    "country": "US",
    "region_id": "57",
    "telephone": "5551234",
}
CUSTOMER = {"firstname": "Veronica", "lastname": "Costello", "email": "roni@example.com", "password": "Secret123!"}


class TestPay(Payment):
    """The customer pays on the provider's page and comes back"""

    code = "testpay"
    hosts = ("https://pay.test",)

    def begin(self, cart, return_url, cancel_url):
        return f"https://pay.test/session?amount={cart.total:.2f}&back={return_url}"

    def data(self, answer):
        return {"testpay": {"session": answer.get("session", "")}}


@pytest.fixture(scope="module")
def shop(magento):
    return Magento(magento.db, KEY, search_server=FakeSearch)


@pytest.fixture
def api(shop):
    return FakeMagentoApi(shop)


@pytest.fixture
def browser(shop, api):
    """A visitor's browser, with its cookies"""
    return TestClient(create_app(shop, SETTINGS, [*OFFLINE, TestPay()], api), headers=OWN, follow_redirects=False)


@pytest.fixture
def queries(shop):
    """The SQL queries of a test"""
    seen = []
    shop.db.watch = seen.append
    yield seen
    shop.db.watch = None


@pytest.fixture(scope="module")
def jacket(shop):
    """A configurable product: its page and the options of its first variant"""
    catalog = TestClient(create_app(shop, Settings())).get("/api/products", params={"size": 1}).json()
    product = TestClient(create_app(shop, Settings())).get(f"/api/products/{catalog['items'][0]['sku']}").json()
    return product


def order(browser, payment="checkmo", total=None):
    """Through the checkout with what is in the cart"""
    assert browser.post("/checkout", data={"email": "ann@example.com", **ADDRESS}).headers["location"] == "/checkout/payment"
    page = browser.get("/checkout/payment").text
    shown = re.search(r'name="total" value="([\d.]+)"', page)[1]
    return browser.post("/checkout/order", data={"shipping": "flatrate/flatrate", "payment": payment, "total": total or shown})


# pages


@pytest.mark.parametrize(
    "address, text",
    [
        ("/", "New products"),
        ("/gear/bags.html", "<h1>Bags</h1>"),
        ("/catalogsearch/result?q=jacket", "Search: jacket"),
        ("/joust-duffle-bag.html", "Joust Duffle Bag"),
        ("/catalog/product/view/id/1", "Joust Duffle Bag"),
        ("/about-us", "About us"),
        ("/checkout/cart", "Your cart is empty"),
        ("/customer/account/login", "Log in"),
        ("/robots.txt", "Disallow: /checkout"),
        ("/sitemap.xml", "/joust-duffle-bag.html</loc>"),
    ],
)
def test_pages(browser, address, text):
    answer = browser.get(address)
    assert answer.status_code == 200 and text in answer.text


@pytest.mark.parametrize("address", ["/no-such-page", "/gear/bags.html?p=999", "/catalog/product/view/id/99999999", "/a/" + "b" * 300])
def test_what_is_not_there_is_a_404_page_of_the_shop(browser, address):
    answer = browser.get(address)
    assert answer.status_code == 404 and "Page not found" in answer.text and 'role="search"' in answer.text


def test_an_account_page_asks_to_log_in(browser):
    assert browser.get("/customer/account").headers["location"] == "/customer/account/login"


def test_a_category_page_reads_nothing_twice(browser, queries):
    browser.get("/women/tops-women.html")  # the menu, the footer, settings and attributes are known from here on
    queries.clear()

    page = browser.get("/women/tops-women.html").text

    assert '<a href="/women.html">Women</a>' in page and "Jackets" in page
    assert len([one for one in queries if "FROM catalog_category_entity_" in one]) == 2, "the category with those above, then its children"
    assert not [one for one in queries if "cms_block" in one], "the footer is remembered"
    assert len(queries) == len(set(queries))


def test_more_products_need_no_more_queries(browser, queries):
    counts = []
    for size in (12, 24):
        browser.get(f"/gear/bags.html?product_list_limit={size}")  # settings and attributes are known from here on
        queries.clear()
        assert browser.get(f"/gear/bags.html?product_list_limit={size}").text.count('class="card"') == size
        counts.append(len(queries))
    assert counts[1] <= counts[0], "a query for every product:\n" + "\n".join(queries)


def test_the_address_says_what_the_search_engine_is_asked(browser, shop):
    browser.get("/gear/bags.html?color=49,50&price=10-20&product_list_order=price&product_list_dir=desc&p=2&no_such_filter=1&size=x")
    asked = shop.search_server.asked
    must = asked["query"]["bool"]["must"]
    assert {"terms": {"color": ["49", "50"]}} in must and {"range": {"price_0_1": {"gte": 10.0, "lte": 19.99}}} in must
    assert len(must) == 4 and asked["from"] == 12 and asked["sort"][0] == {"price_0_1": {"order": "desc"}}


@pytest.mark.parametrize(
    "params, filters",
    [
        ({"color": "49"}, {"color": ["49"]}),
        ({"price": "-20"}, {"price": (None, 19.99)}),
        ({"price": "10-"}, {"price": (10.0, None)}),
        ({"price": "-", "color": "red", "size": "1,2,", "q": "bag"}, {}),
    ],
)
def test_filters_of_an_address(params, filters):
    assert filters_of(params) == filters


def test_a_product_page_is_ready_for_search_engines(browser):
    page = browser.get("/joust-duffle-bag.html").text
    data = [json.loads(one) for one in re.findall(r'<script type="application/ld\+json">(.*?)</script>', page)]
    product = next(one for one in data if one["@type"] == "Product")
    assert product["offers"] == {
        "@type": "Offer",
        "price": "34.00",
        "priceCurrency": "USD",
        "availability": "https://schema.org/InStock",
        "url": "http://testserver/joust-duffle-bag.html",
    }
    assert '<link rel="canonical" href="http://testserver/joust-duffle-bag.html">' in page


def test_a_configurable_product_has_its_choices(browser, jacket):
    page = browser.get(jacket["url"]).text
    variants = json.loads(re.search(r'<script type="application/json" id="variants">(.*?)</script>', page)[1])
    assert len(variants) == len(jacket["variants"]) > 1
    assert all(f'value="{value["uid"]}"' in page for option in jacket["options"] for value in option["values"])


def test_the_texts_of_the_admin_get_their_links(shop):
    class Blocks:
        def blocks(self, identifiers, store):
            return {"inner": {"content": 'in <img src="{{media url="wysiwyg/a.jpg"}}">'}} if "inner" in identifiers else {}

    content = Content(Magento(shop.db, cms=lambda magento: Blocks()))
    text = '<a href="{{store url="about-us"}}">us</a> {{block id="inner"}} {{block id="missing"}}{{widget type="Some\\Php\\Class"}}'
    media = shop.images.base_url(shop.stores.get())
    assert content.render(text, shop.stores.get()) == f'<a href="/about-us">us</a> in <img src="{media}wysiwyg/a.jpg"> '


def test_a_theme_changes_one_template(shop, tmp_path):
    (tmp_path / "templates" / "parts").mkdir(parents=True)
    (tmp_path / "templates" / "parts" / "logo.html").write_text("<b>My own shop</b>")
    page = TestClient(create_app(shop, Settings(theme=str(tmp_path)))).get("/no-such-page").text
    assert "My own shop" in page and "/static/shop.css?v=" in page


# security


def test_a_form_from_another_site_is_refused(browser, api):
    for headers in (
        {"sec-fetch-site": "cross-site"},
        {"sec-fetch-site": "same-site"},
        {"sec-fetch-site": "", "origin": "https://evil.example"},
    ):
        assert browser.post("/checkout/cart", data={"sku": "24-MB01"}, headers=headers).status_code == 403
    assert not api.carts
    assert (
        browser.post("/checkout/cart", data={"sku": "24-MB01"}, headers={"sec-fetch-site": "", "origin": "http://testserver"}).status_code
        == 303
    )


def test_pages_allow_scripts_only_from_the_shop_and_its_payments(browser):
    headers = browser.get("/").headers
    assert "script-src 'self' https://pay.test;" in headers["content-security-policy"] and headers["x-content-type-options"] == "nosniff"
    assert "unsafe" not in headers["content-security-policy"].split("script-src")[1].split(";")[0]


def test_the_session_needs_a_long_secret():
    with pytest.raises(ValueError, match="STOREFRONT_SECRET"):
        Settings(magento_url="http://magento.test", secret="short")


def test_a_catalog_without_magento_has_no_cart(shop):
    browser = TestClient(create_app(shop, Settings()), headers=OWN)
    assert "Add to cart" not in browser.get("/joust-duffle-bag.html").text
    assert browser.post("/checkout/cart", data={"sku": "24-MB01"}).status_code == 404
    assert browser.post("/api/carts").status_code == 501


# cart and checkout


def test_a_guest_buys(browser, api):
    assert browser.post("/checkout/cart", data={"sku": "24-MB01", "quantity": "2"}).headers["location"] == "/checkout/cart"
    cart = browser.get("/checkout/cart").text
    assert "Added to your cart" in cart and "$20.00" in cart and "Cart <b>2</b>" in cart
    assert order(browser).headers["location"] == "/checkout/success"
    assert "000000001" in browser.get("/checkout/success").text
    assert "Your cart is empty" in browser.get("/checkout/cart").text
    placed = api.orders[0]
    assert (placed["email"], placed["address"]["city"], placed["payment"], placed["shipping"]["carrier_code"]) == (
        "ann@example.com",
        "Austin",
        {"code": "checkmo"},
        "flatrate",
    )


def test_the_cart_changes(browser):
    browser.post("/checkout/cart", data={"sku": "24-MB01", "quantity": "3"})
    uid = re.search(r'name="uid" value="(\w+)"', browser.get("/checkout/cart").text)[1]
    browser.post("/checkout/cart/item", data={"uid": uid, "quantity": "5"})
    browser.post("/checkout/cart/coupon", data={"code": "HALF"})
    assert "$25.00" in browser.get("/checkout/cart").text
    browser.post("/checkout/cart/coupon", data={"code": "NOPE"})
    assert "The coupon code isn&#39;t valid" in browser.get("/checkout/cart").text
    browser.post("/checkout/cart/coupon", data={"remove": "1"})
    browser.post("/checkout/cart/item", data={"uid": uid, "quantity": "0"})
    assert "Your cart is empty" in browser.get("/checkout/cart").text


def test_htmx_gets_only_the_changed_part(browser):
    part = browser.post("/checkout/cart", data={"sku": "24-MB01"}, headers={"hx-request": "true"})
    assert part.text.lstrip().startswith('<span id="cart-link">') and "Added to your cart" in part.text and "<html" not in part.text
    wrong = browser.post("/checkout/cart", data={"sku": "no-such"}, headers={"hx-request": "true"})
    assert "Could not find a product" in wrong.text and "Cart <b>1</b>" in wrong.text


def test_the_chosen_options_and_the_parts_of_a_group_go_into_the_cart(browser, api, jacket):
    chosen = {f"option_{option['code']}": option["values"][0]["uid"] for option in jacket["options"]}
    browser.post("/checkout/cart", data={"sku": jacket["sku"], **chosen})
    browser.post("/checkout/cart", data={"is_group": "1", "quantity_24-MB01": "2", "quantity_24-MB02": "0", "quantity_24-MB03": "1"})
    items = next(iter(api.carts.values()))["items"]
    assert [(one["sku"], one["quantity"], len(one["selected_options"])) for one in items] == [
        (jacket["sku"], 1, len(jacket["options"])),
        ("24-MB01", 2, 0),
        ("24-MB03", 1, 0),
    ]
    browser.post("/checkout/cart", data={"is_group": "1", "quantity_24-MB01": "0"})
    assert "Choose how many." in browser.get("/checkout/cart").text


@pytest.mark.parametrize(
    "change, message",
    [
        ({"lastname": ""}, "Check the last name."),
        ({"email": "not an e-mail"}, "Check the e-mail address."),
        ({"country": "Texas"}, "Check the country."),
    ],
)
def test_a_wrong_address_is_said_in_words(browser, change, message):
    browser.post("/checkout/cart", data={"sku": "24-MB01"})
    answer = browser.post("/checkout", data={"email": "ann@example.com", **ADDRESS, **change})
    assert answer.status_code == 422 and message in answer.text and 'value="Austin"' in answer.text


@pytest.mark.parametrize("payment", ["checkmo", "testpay"])
def test_an_order_is_placed_only_for_the_total_that_was_shown(browser, api, payment):
    browser.post("/checkout/cart", data={"sku": "24-MB01"})
    assert order(browser, payment, total="1.00").headers["location"] == "/checkout/payment"
    assert "The total is now 15.00 USD" in browser.get("/checkout/payment").text and not api.orders


def test_the_order_button_pressed_twice_is_one_order(browser, api):
    browser.post("/checkout/cart", data={"sku": "24-MB01"})
    order(browser)
    again = browser.post("/checkout/order", data={"shipping": "flatrate/flatrate", "payment": "checkmo", "total": "15.00"})
    assert again.headers["location"] == "/checkout/success" and len(api.orders) == 1


def test_when_magento_is_silent_the_customer_is_told_to_look_before_trying_again(browser, api, monkeypatch):
    browser.post("/checkout/cart", data={"sku": "24-MB01"})

    def silent(**_):
        raise MagentoDown("ReadTimeoutError")

    monkeypatch.setattr(api, "placeOrder", silent)
    assert order(browser).headers["location"] == "/checkout/cart"
    assert "The order may have been placed" in browser.get("/checkout/cart").text


# payments


def test_only_the_payments_that_the_shop_handles_are_offered(browser):
    browser.post("/checkout/cart", data={"sku": "24-MB01"})
    browser.post("/checkout", data={"email": "ann@example.com", **ADDRESS})
    assert re.findall(r'name="payment" value="(\w+)"', browser.get("/checkout/payment").text) == ["checkmo", "testpay"]
    assert order(browser, "unknown_gateway").headers["location"] == "/checkout/payment"
    assert "Choose another way to pay." in browser.get("/checkout/payment").text


def test_a_payment_on_the_providers_page(browser, api):
    browser.post("/checkout/cart", data={"sku": "24-MB01"})
    assert order(browser, "testpay").headers["location"] == "https://pay.test/session?amount=15.00&back=http://testserver/checkout/return"
    assert not api.orders
    assert browser.get("/checkout/return?session=abc").headers["location"] == "/checkout/success"
    assert api.orders[0]["payment"] == {"code": "testpay", "testpay": {"session": "abc"}}
    assert browser.get("/checkout/return?session=abc").headers["location"] == "/checkout/success" and len(api.orders) == 1


def test_a_cart_that_changed_while_the_customer_was_paying_is_not_ordered(browser, api):
    browser.post("/checkout/cart", data={"sku": "24-MB01"})
    order(browser, "testpay")
    next(iter(api.carts.values()))["items"][0]["quantity"] = 3
    assert browser.get("/checkout/return?session=abc").headers["location"] == "/checkout/payment"
    assert "The total is now 35.00 USD" in browser.get("/checkout/payment").text and not api.orders


def test_coming_back_without_having_gone_orders_nothing(browser, api):
    browser.post("/checkout/cart", data={"sku": "24-MB01"})
    assert browser.get("/checkout/return?session=abc").headers["location"] == "/checkout/cart" and not api.orders


# customers


def test_a_customer_registers_logs_in_and_sees_the_orders(browser, api):
    browser.post("/checkout/cart", data={"sku": "24-MB01"})
    assert browser.post("/customer/account/create", data=CUSTOMER).headers["location"] == "/customer/account"
    assert "Cart <b>1</b>" in browser.get("/").text  # the guest's cart came along
    assert order(browser).headers["location"] == "/checkout/success"
    assert "api.setGuestEmailOnCart" not in [f"api.{name}" for name in api.asked]
    account = browser.get("/customer/account").text
    assert "Veronica Costello" in account and "000000001" in account
    assert browser.post("/customer/account/logout").headers["location"] == "/"
    assert browser.get("/customer/account").headers["location"] == "/customer/account/login"


def test_nothing_of_the_guest_stays_in_the_session_of_the_customer(browser, api):
    api.customers[CUSTOMER["email"]] = CUSTOMER["password"]
    browser.post("/checkout/cart", data={"sku": "24-MB01"})
    order(browser)
    browser.post("/customer/account/login", data=CUSTOMER)
    assert browser.get("/checkout/success").headers["location"] == "/checkout/cart"


def test_a_wrong_password_stays_on_the_login_page_without_the_password(browser):
    answer = browser.post("/customer/account/login", data={"email": "roni@example.com", "password": "Wrong-password"})
    assert answer.status_code == 422 and "The account sign-in was incorrect." in answer.text
    assert 'value="roni@example.com"' in answer.text and "Wrong-password" not in answer.text


def test_a_cart_of_somebody_else_is_not_shown(browser, api, shop):
    other = api.customerCart(token="another customer")["id"]
    api.addProductsToCart(other, [{"sku": "24-MB01", "quantity": 7, "selected_options": []}], token="another customer")
    assert browser.get(f"/api/carts/{other}").status_code == 401


# the JSON API


def test_the_api_lists_and_shows_products(browser):
    listing = browser.get("/api/products", params={"category": 4, "size": 3, "page": 2, "sort": "-price"}).json()
    assert (len(listing["items"]), listing["page"], listing["size"], listing["sort"]) == (3, 2, 3, "-price") and listing["sorts"]
    card = listing["items"][0]
    product = browser.get(f"/api/products/{card['sku']}").json()
    assert {name: product[name] for name in card} == card and product["options"] and product["variants"] and product["gallery"]
    assert browser.get("/api/route", params={"url": product["url"]}).json() == {
        "type": "product",
        "id": product["id"],
        "url": product["url"],
        "redirect": 0,
    }


@pytest.mark.parametrize(
    "address, status",
    [
        ("/api/products/no-such-sku", 404),
        ("/api/categories/99999999", 404),
        ("/api/products?category=99999999", 404),
        ("/api/pages/no-such", 404),
        ("/api/route?url=/no-such", 404),
        ("/api/products?size=1000", 422),
        ("/api/products?page=0", 422),
        ("/api/categories/x", 422),
        ("/api/carts/short", 422),
        ("/api/nothing", 404),
    ],
)
def test_the_api_answers_mistakes_in_json(browser, address, status):
    answer = browser.get(address)
    assert answer.status_code == status and answer.json()["detail"]


def test_the_api_knows_the_customer_by_the_token(browser, shop):
    customer = shop.db.one("SELECT entity_id FROM customer_entity WHERE is_active = 1 ORDER BY entity_id LIMIT 1")["entity_id"]
    assert browser.get("/api/menu", headers={"authorization": token(shop, customer)}).status_code == 200
    assert browser.get("/api/menu", headers={"authorization": token(shop, customer, exp=1)}).status_code == 401
    assert browser.get("/api/menu", headers={"store": "no-such-store"}).status_code == 404
    assert browser.get("/api/customers/me").status_code == 401


def test_an_order_through_the_api(browser, api):
    cart = browser.post("/api/carts").json()
    address = f"/api/carts/{cart['id']}"
    cart = browser.post(f"{address}/items", json=[{"sku": "24-MB01", "quantity": 2}, {"sku": "24-MB02"}]).json()
    assert (cart["quantity"], cart["total"], [one["sku"] for one in cart["items"]]) == (3, 30, ["24-MB01", "24-MB02"])
    assert browser.patch(f"{address}/items/{cart['items'][1]['uid']}", json={"quantity": 4}).json()["quantity"] == 6
    assert browser.delete(f"{address}/items/{cart['items'][1]['uid']}").json()["quantity"] == 2
    assert browser.put(f"{address}/coupon", json={"code": "HALF"}).json()["total"] == 10
    assert browser.delete(f"{address}/coupon").json()["coupons"] == []
    delivery = {"email": "ann@example.com", "address": {**ADDRESS, "region_id": 57}}
    cart = browser.put(f"{address}/delivery", json=delivery).json()
    assert cart["shipping"]["code"] == "flatrate/flatrate" and cart["total"] == 25 and cart["address"]["city"] == "Austin"
    assert [one["code"] for one in cart["payment_methods"]] == ["checkmo", "testpay"]
    assert browser.put(f"{address}/payment", json={"code": "checkmo"}).status_code == 200
    assert browser.post(f"{address}/order").json() == {"number": "000000001"}
    assert browser.get(address).status_code == 404 and len(api.orders) == 1


@pytest.mark.parametrize(
    "method, path, body, status",
    [
        ("post", "/items", [{"sku": "no-such"}], 422),
        ("post", "/items", [], 422),
        ("post", "/items", [{"sku": "24-MB01", "quantity": -1}], 422),
        ("post", "/items", [{"sku": "24-MB01", "price": 1}], 422),
        ("put", "/coupon", {"code": "NOPE"}, 422),
        ("put", "/payment", {"code": "unknown_gateway"}, 422),
        ("put", "/shipping", {"code": "flatrate"}, 422),
        ("put", "/delivery", {"address": {**ADDRESS, "region_id": 57}}, 422),
        ("post", "/merge", None, 401),
        ("post", "/order", None, 422),
    ],
)
def test_the_api_refuses_what_is_wrong(browser, method, path, body, status):
    cart = browser.post("/api/carts").json()["id"]
    answer = browser.request(method, f"/api/carts/{cart}{path}", json=body)
    assert answer.status_code == status and answer.json()["detail"], answer.text


def test_a_wrong_password_is_not_repeated_by_the_api(browser):
    answer = browser.post("/api/customers/token", json={"email": "roni@example.com", "password": "Secret123!" * 30})
    assert answer.status_code == 422 and "Secret123!" not in answer.text


def test_the_api_describes_itself(browser):
    paths = browser.get("/api/openapi.json").json()["paths"]
    assert {"/api/products", "/api/carts/{id}/order", "/api/customers/token"} <= set(paths) and "/graphql" not in paths
    assert browser.get("/api/docs").status_code == 200
    assert (
        browser.post("/graphql", json={"query": "{ storeConfig { store_code } }"}).json()["data"]["storeConfig"]["store_code"] == "default"
    )


# Magento's answers


class Answer:
    def __init__(self, body, status=200):
        self.data, self.status = body if isinstance(body, bytes) else json.dumps(body).encode(), status


@pytest.mark.parametrize(
    "answer, problem, text",
    [
        ({"errors": [{"message": "No such cart", "extensions": {"category": "graphql-no-such-entity"}}]}, Refused, "No such cart"),
        ({"errors": [{"message": "SQLSTATE: secret", "extensions": {"category": "internal"}}]}, MagentoDown, "an error inside Magento"),
        ({"errors": [{"message": "Syntax Error"}]}, MagentoDown, "an error inside Magento"),
        (b"<html>502 Bad Gateway</html>", MagentoDown, "JSONDecodeError"),
        ({}, MagentoDown, "HTTP 200"),
    ],
)
def test_only_what_magento_says_to_visitors_reaches_them(monkeypatch, answer, problem, text):
    api = MagentoApi("http://magento.test")
    monkeypatch.setattr(api.http, "request", lambda *_, **__: Answer(answer))
    with pytest.raises(problem, match=re.escape(text)):
        api.ask("{ cart }", {"code": "default"})
