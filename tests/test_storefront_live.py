"""The shop with a real Magento and its search engine: a guest and a customer buy, through the pages and through the JSON API.

    MAGENTO_URL=http://127.0.0.1:8080 MAGENTO_CRYPT_KEY=... pytest tests/test_storefront_live.py

It places orders and creates a customer: only for a shop made for tests.
"""

import os
import re
import time
import uuid

import pytest
from fastapi.testclient import TestClient

from pygento.storefront.app import create_app
from pygento.storefront.settings import Settings

URL = os.getenv("MAGENTO_URL")
pytestmark = pytest.mark.skipif(not URL or not os.getenv("MAGENTO_CRYPT_KEY"), reason="MAGENTO_URL or MAGENTO_CRYPT_KEY is not set")

ADDRESS = {
    "firstname": "Ann",
    "lastname": "Bee",
    "street": "1 Main",
    "city": "Austin",
    "postcode": "78701",
    "country": "US",
    "region_id": 57,
    "telephone": "5551234",
}


@pytest.fixture(scope="module")
def app(magento):
    return create_app(magento, Settings(magento_url=URL, secret=uuid.uuid4().hex, secure_cookie=False))


@pytest.fixture
def browser(app):
    return TestClient(app, headers={"sec-fetch-site": "same-origin"}, follow_redirects=False)


def orders_in(magento):
    return magento.db.one("SELECT COUNT(*) AS total FROM sales_order")["total"]


def test_the_filters_of_a_category_narrow_it(browser):
    listing = browser.get("/api/products", params={"category": 23}).json()
    color = next(one for one in listing["filters"] if one["code"] == "color")
    option = color["options"][0]
    narrowed = browser.get("/api/products", params={"category": 23, "color": option["value"], "size": 100}).json()
    assert 0 < narrowed["total"] == option["count"] < listing["total"] and len(narrowed["items"]) == narrowed["total"]
    page = browser.get(f"/women/tops-women/jackets-women.html?color={option['value']}").text
    assert page.count('class="card"') == min(narrowed["total"], 12) and f"{option['label']} &times;" in page


def test_a_search_finds_and_sorts(browser):
    found = browser.get("/api/products", params={"q": "yoga bag", "sort": "price", "facets": False, "size": 50}).json()
    # a downloadable product is sorted by the price with its links and shown without them, by Magento too
    prices = [one["price"]["final"] for one in found["items"] if one["type"] == "simple"]
    assert found["total"] > 1 and prices == sorted(prices) and found["sorts"][0]["value"] == "relevance"


def test_a_guest_buys_a_jacket_through_the_pages(browser, magento):
    jacket = browser.get("/api/products", params={"category": 23, "size": 1}).json()["items"][0]
    variant = next(one for one in browser.get(f"/api/products/{jacket['sku']}").json()["variants"] if one["in_stock"])
    before = orders_in(magento)
    chosen = {f"option_{number}": uid for number, uid in enumerate(variant["options"])}
    browser.post("/checkout/cart", data={"sku": jacket["sku"], "quantity": "2", **chosen})
    cart = browser.get("/checkout/cart").text
    assert jacket["name"] in cart and "Added to your cart" in cart
    assert browser.post("/checkout", data={"email": "ann@example.com", **ADDRESS}).headers["location"] == "/checkout/payment"
    payment = browser.get("/checkout/payment").text
    shipping = re.search(r'name="shipping" value="([^"]+)" required checked', payment)[1]
    total = re.search(r'name="total" value="([\d.]+)"', payment)[1]
    assert float(total) > 2 * variant["price"]["final"]
    placed = browser.post("/checkout/order", data={"shipping": shipping, "payment": "checkmo", "total": total})
    assert placed.headers["location"] == "/checkout/success"
    number = re.search(r"<strong>(\d+)</strong>", browser.get("/checkout/success").text)[1]
    order = magento.db.one(
        "SELECT grand_total, customer_email, total_qty_ordered FROM sales_order WHERE increment_id = :number", number=number
    )
    assert (f"{order['grand_total']:.2f}", order["customer_email"], int(order["total_qty_ordered"])) == (total, "ann@example.com", 2)
    assert orders_in(magento) == before + 1


def test_a_customer_buys_through_the_api_and_sees_the_order(browser):
    login = {"email": f"{uuid.uuid4().hex}@example.com", "password": "Secret-123-abc"}
    assert browser.post("/api/customers", json={**login, "firstname": "Ann", "lastname": "Bee"}).status_code == 201
    assert browser.post("/api/customers/token", json={**login, "password": "Wrong-123-abc"}).status_code == 401
    guest = browser.post("/api/carts").json()["id"]
    browser.post(f"/api/carts/{guest}/items", json=[{"sku": "24-MB01", "quantity": 2}])
    own = {"authorization": f"Bearer {browser.post('/api/customers/token', json=login).json()['token']}"}
    assert browser.get(f"/api/carts/{guest}", headers=own).status_code == 401
    cart = browser.post(f"/api/carts/{guest}/merge", headers=own).json()
    address = f"/api/carts/{cart['id']}"
    assert cart["quantity"] == 2 and browser.get(address).status_code == 401
    cart = browser.put(f"{address}/delivery", json={"address": ADDRESS}, headers=own).json()
    assert cart["shipping"] and cart["total"] == 68 + cart["shipping"]["amount"]
    assert browser.put(f"{address}/payment", json={"code": cart["payment_methods"][0]["code"]}, headers=own).status_code == 200
    number = browser.post(f"{address}/order", headers=own).json()["number"]
    me = browser.get("/api/customers/me", headers=own).json()
    assert [(one["number"], one["total"]) for one in me["orders"]] == [(number, cart["total"])]


def test_a_customer_logs_in_on_the_pages(browser):
    login = {"email": f"{uuid.uuid4().hex}@example.com", "password": "Secret-123-abc"}
    browser.post("/checkout/cart", data={"sku": "24-MB01"})
    created = browser.post("/customer/account/create", data={**login, "firstname": "Ann", "lastname": "Bee"})
    assert created.headers["location"] == "/customer/account"
    assert "Ann Bee" in browser.get("/customer/account").text and "Cart <b>1</b>" in browser.get("/").text
    browser.post("/customer/account/logout")
    assert browser.get("/customer/account").headers["location"] == "/customer/account/login"
    assert browser.post("/customer/account/login", data={**login, "password": "Wrong-123-abc"}).status_code == 422
    time.sleep(1.1)  # Magento refuses a token that it made in the second of the logout
    assert browser.post("/customer/account/login", data=login).headers["location"] == "/customer/account"
    assert "Cart <b>1</b>" in browser.get("/").text  # the cart of the customer is still there
