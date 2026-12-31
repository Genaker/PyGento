"""PyGento's GraphQL without a search server and without Magento: how many queries it needs, what it asks the search
engine, tokens of customers, and HTTP."""
import time
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event

from pygento import Magento
from pygento.graphql.app import create_app
from pygento.graphql.server import GraphQL

from fakes import KEY, FakeSearch, token

CARDS = """query($size: Int) { products(filter: {category_id: {eq: "21"}}, pageSize: $size) { total_count items { uid sku name url_key stock_status
  small_image { url } media_gallery { url } rating_summary reviews { items { nickname } } categories { name breadcrumbs { category_name } }
  price_range { minimum_price { final_price { value } } } price_tiers { quantity } related_products { sku name }
  ... on ConfigurableProduct { configurable_options { label values { label } } variants { attributes { label } product { sku name small_image { url } } } } } } }"""


@pytest.fixture(scope="module")
def shop(magento):
    return Magento(magento.db, KEY, search_server=FakeSearch)


@pytest.fixture(scope="module")
def graphql(shop):
    return GraphQL(shop)


@pytest.fixture(scope="module")
def http(shop):
    return TestClient(create_app(shop))


@pytest.fixture
def queries(shop):
    """The SQL queries of a test"""
    seen = []

    def note(connection, cursor, statement, *_):
        seen.append(statement)
    event.listen(shop.db.engine, "before_cursor_execute", note)
    yield seen
    event.remove(shop.db.engine, "before_cursor_execute", note)


def test_more_products_need_no_more_queries(graphql, queries):
    counts = []
    for size in (2, 24):
        graphql.answer({"query": CARDS, "variables": {"size": size}})  # settings and attributes are known from here on
        queries.clear()
        answer = graphql.answer({"query": CARDS, "variables": {"size": size}})
        assert len(answer["data"]["products"]["items"]) == size
        counts.append(len(queries))
    assert counts[1] <= counts[0], "a query for every product:\n" + "\n".join(queries)


def test_only_what_is_asked_is_read(graphql, queries):
    query = '{ products(filter: {sku: {eq: "MH01"}}) { items { sku name } } }'
    graphql.answer({"query": query})
    queries.clear()
    assert graphql.answer({"query": query})["data"]["products"]["items"][0]["sku"] == "MH01"
    assert not [one for one in queries if "gallery" in one or "review" in one or "tier_price" in one]


@pytest.mark.parametrize("arguments, condition", [
    ('filter: {category_id: {in: ["3", "4"]}}', {"terms": {"category_ids": [3, 4]}}),
    ('filter: {category_id: {eq: "3"}, price: {from: "10", to: "50"}}', {"range": {"price_0_1": {"gte": 10.0, "lte": 50.0}}}),
    ('filter: {color: {in: ["49", "50"]}}', {"terms": {"color": ["49", "50"]}}),
    ('search: "bag"', {"terms": {"visibility": [3, 4]}}),
])
def test_filters_go_to_the_search_engine(graphql, shop, arguments, condition):
    answer = graphql.answer({"query": f"{{ products({arguments}, pageSize: 3) {{ total_count items {{ sku }} }} }}"})
    assert len(answer["data"]["products"]["items"]) == 3
    assert condition in shop.search_server.asked["query"]["bool"]["must"]


@pytest.mark.parametrize("query", [
    "{ products(pageSize: 5) { total_count } }",
    '{ products(filter: {no_such_attribute: {eq: "1"}}) { total_count } }',
    '{ products(filter: {category_id: {eq: "x"}}) { total_count } }',
    '{ products(filter: {category_id: {eq: "3"}}, pageSize: 5, currentPage: 99) { total_count } }',
    "{ storeConfig { store_code } nothing }",
    "{ storeConfig {",
    "", None, 5,
])
def test_an_error_comes_without_data(graphql, query):
    answer = graphql.answer({"query": query})
    assert answer["errors"][0]["message"] and "data" not in answer


def test_what_breaks_inside_is_not_shown(graphql, shop, monkeypatch):
    def broken(*_):
        raise RuntimeError("password of the database")
    monkeypatch.setattr(shop.stores, "config", broken)
    answer = graphql.answer({"query": '{ products(filter: {category_id: {eq: "3"}}) { total_count } }'})
    assert "password" not in str(answer) and answer["errors"]


def test_a_customer_gets_the_group(shop):
    store = shop.stores.get()
    customer = shop.db.one("SELECT entity_id, group_id FROM customer_entity WHERE is_active = 1 ORDER BY entity_id LIMIT 1")
    assert shop.customers.store_for(store, token(shop, customer["entity_id"]))["customer_group_id"] == customer["group_id"]
    assert shop.customers.store_for(store, None)["customer_group_id"] == 0


def test_wrong_tokens_are_errors(graphql, shop):
    customer = shop.db.one("SELECT entity_id FROM customer_entity WHERE is_active = 1 ORDER BY entity_id LIMIT 1")["entity_id"]
    good = token(shop, customer)
    head, _, sign = good.removeprefix("Bearer ").split(".")
    other = token(shop, customer + 1).split(".")[1]
    wrong = {
        "expired": token(shop, customer, exp=int(time.time()) - 1), "of an admin": token(shop, customer, utypid=2),
        "nobody": token(shop, 99999999), "another customer": f"Bearer {head}.{other}.{sign}", "not signed": good.rsplit(".", 1)[0] + ".",
        "no token": "Bearer", "basic": good.replace("Bearer", "Basic"), "letters": "Bearer ї.ї.ї",
    }
    query = {"query": "{ storeConfig { store_code } }"}
    assert "data" in graphql.answer(query, authorization=good)
    assert [name for name, one in wrong.items() if "errors" not in graphql.answer(query, authorization=one)] == []


def test_old_catalog_rules_give_no_discount(shop, monkeypatch):
    """Without Magento's cron the price index keeps the discount of yesterday"""
    store, day = shop.stores.get(), date(2020, 1, 1)
    select = shop.db.select

    def with_a_rule(sql, **values):
        if "catalogrule_product_price" in sql:
            return [{"id": 1, "price": 50}] if day < values["today"] else []
        return select(sql, **values)
    monkeypatch.setattr(shop.db, "select", with_a_rule)
    assert shop.prices.without_old_rules([1], store)[1] <= 50
    day = date.today() + timedelta(days=2)
    assert shop.prices.without_old_rules([1], store) == {}


def test_http(http):
    query = "{ storeConfig { store_code } }"
    answers = [http.post("/graphql", json={"query": query}), http.get("/graphql", params={"query": query}),
               http.post("/graphql", json={"query": query}, headers={"Store": "default"})]
    assert [one.json() for one in answers] == [{"data": {"storeConfig": {"store_code": "default"}}}] * 3
    assert http.post("/graphql", content="{").status_code == 400
    assert http.get("/graphql", params={"query": query, "variables": "{"}).status_code == 400
    assert "errors" in http.post("/graphql", json=[1]).json()
    assert "errors" in http.post("/graphql", json={"query": query}, headers={"Store": "no-such-store"}).json()
    assert "no-store" in http.post("/graphql", json={"query": query}, headers={"Authorization": "Bearer x"}).headers["cache-control"]


def test_a_sku_gives_the_id_of_its_product(shop):
    id = shop.products.id_of("24-MB01")

    assert shop.db.one("SELECT sku FROM catalog_product_entity WHERE entity_id = :id", id=id)["sku"] == "24-MB01"
    assert shop.products.id_of("no such sku") is None


def test_addresses_of_the_catalog_leave_out_what_is_not_seen_alone(shop):
    store = shop.stores.get()
    hidden = shop.urls.of("product", [shop.products.id_of("MH01-XS-Black")], store)

    found = shop.urls.of_products_in_catalog(store, 45000)

    assert "joust-duffle-bag.html" in found
    assert not set(hidden.values()) & set(found)
    assert len(shop.urls.of_products_in_catalog(store, 3)) == 3


def test_sql_is_written_only_in_the_library_classes():
    import pathlib
    import re

    root = pathlib.Path(__file__).parent.parent / "pygento"
    outside = [str(file.relative_to(root)) for folder in ("storefront", "graphql") for file in (root / folder).rglob("*.py")
               if re.search(r"\bSELECT\b|\.db\.(select|one)\(", file.read_text())]

    assert outside == []
