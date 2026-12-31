"""Similar products, search by meaning and products bought together: in the library, on the pages and in the JSON API."""

import json
import threading
import time

import pytest
from fakes import KEY, FakeMeaning, FakeSearch
from fastapi.testclient import TestClient
from sqlalchemy import text

from pygento import Magento
from pygento.ai import BoughtTogether, Indexer, Meaning
from pygento.storefront.app import create_app
from pygento.storefront.settings import Settings

pytest.importorskip("numpy")
BAG = "24-MB01"  # Joust Duffle Bag


@pytest.fixture(scope="module")
def shop(magento, tmp_path_factory):
    patch = pytest.MonkeyPatch()
    patch.setenv("AI_CACHE", str(tmp_path_factory.mktemp("ai")))
    yield Magento(magento.db, KEY, search_server=FakeSearch, meaning=FakeMeaning)
    patch.undo()


@pytest.fixture(scope="module")
def store(shop):
    store = shop.stores.get()
    shop.meaning.known(store)
    shop.bought_together.known(store)
    return store


@pytest.fixture
def browser(shop, store):
    return TestClient(create_app(shop, Settings(ai=True)), follow_redirects=False)


def names(shop, store, ids):
    return [one["name"] for one in shop.products.load(ids, store, visibilities=None)]


# the library


def test_similar_products_are_close_in_meaning_and_not_the_product_itself(shop, store):
    bag = shop.products.id_of(BAG)
    found = shop.meaning.similar([bag], store, 5)[bag]
    assert len(found) == 5 and bag not in found
    assert "Bag" in names(shop, store, found)[0] or "Duffle" in names(shop, store, found)[0]


def test_many_products_are_answered_at_once_without_the_database_and_the_model(shop, store):
    ids = [int(id) for id in shop.meaning.known(store).ids[:24]]
    seen, before = [], shop.meaning.embedded
    shop.db.watch = seen.append
    found = shop.meaning.similar([*ids, 999999999], store)
    shop.db.watch = None
    assert all(len(found[id]) == 6 for id in ids) and found[999999999] == []
    assert not seen and shop.meaning.embedded == before


def test_a_text_finds_products_and_nonsense_finds_nothing(shop, store):
    assert any("Bag" in name for name in names(shop, store, shop.meaning.find("duffle bag", store, 5)))
    assert shop.meaning.find("zzzqqq xxxyyy", store) == []
    assert shop.meaning.find("  ", store) == []


def test_products_that_are_not_shown_alone_are_not_found(shop, store):
    index = shop.meaning.known(store)
    hidden = {int(id) for id, visibility in zip(index.ids, index.visibility, strict=True) if visibility == 1}
    found = shop.meaning.similar([int(id) for id in index.ids[:50]], store)
    assert not hidden & {other for some in found.values() for other in some}


def test_the_catalog_is_embedded_once_and_another_worker_reads_the_file(shop, store):
    class Broken(Meaning):
        def embed(self, texts):
            raise AssertionError("embedded again")

    worker = Magento(shop.db, meaning=Broken)
    assert len(worker.meaning.known(store).ids) == len(shop.meaning.known(store).ids)
    assert worker.meaning.learn(store, worker.meaning.known(store)) is worker.meaning.known(store)


def test_after_a_change_only_the_changed_product_is_given_to_the_model(shop, store):
    known = shop.meaning.known(store)
    first = next(int(id) for id, visibility in zip(known.ids, known.visibility, strict=True) if visibility == 4)

    class Changed(FakeMeaning):
        def _version(self, store):
            return "changed"

        def _texts(self, ids, store):
            return [text + " zzzunique" if id == first else text for id, text in zip(ids, super()._texts(ids, store), strict=True)]

    worker = Magento(shop.db, meaning=Changed)
    index = worker.meaning.known(store)
    assert worker.meaning.embedded == 1 and len(index.ids) == len(known.ids)
    changed = [int(id) for id, old, new in zip(known.ids, known.vectors, index.vectors, strict=True) if (old != new).any()]
    assert changed == [first]
    shop.meaning._save(store, shop.meaning.known(store))


def test_the_real_model_understands_what_is_asked(magento, store, monkeypatch, tmp_path):
    pytest.importorskip("fastembed")
    monkeypatch.setenv("AI_CACHE", str(tmp_path))
    found = names(magento, store, magento.meaning.find("something to carry a laptop to work", store, 3))
    assert any(word in " ".join(found) for word in ("Bag", "Backpack", "Tote")), found
    assert magento.meaning.find("car engine oil", store) == []


def test_the_indexer_alone_writes_files_that_any_shop_can_read(shop, store, tmp_path):
    lines = list(Indexer(shop).run(str(tmp_path)))
    similar = json.loads((tmp_path / "default-similar.json").read_text())
    together = json.loads((tmp_path / "default-bought-together.json").read_text())
    bag = shop.products.id_of(BAG)
    assert similar[str(bag)] == shop.meaning.similar([bag], store)[bag] and len(similar) == len(shop.meaning.known(store).ids)
    assert isinstance(together, dict) and any("similar of" in line for line in lines)


@pytest.fixture
def orders(shop, store, engine):
    """Three orders: A with B twice, A with C once, an old one with D, and a variant inside a configurable product"""
    a, b, c, d, child = 1, 2, 3, 4, 5
    baskets = {"AI-TEST-1": [a, b], "AI-TEST-2": [a, b, c], "AI-TEST-3": [a, d]}
    clean = [
        "DELETE FROM sales_order_item WHERE order_id IN (SELECT entity_id FROM sales_order WHERE increment_id LIKE 'AI-TEST-%')",
        "DELETE FROM sales_order WHERE increment_id LIKE 'AI-TEST-%'",
    ]
    item = text(
        "INSERT INTO sales_order_item (order_id, store_id, product_id, sku, created_at, parent_item_id)"
        " VALUES (:order, :store, :product, 'x', :at, :parent)"
    )
    with engine.begin() as connection:
        for sql in clean:
            connection.execute(text(sql))
        for number, products in baskets.items():
            values = {"number": number, "store": store["store_id"]}
            connection.execute(text("INSERT INTO sales_order (increment_id, store_id, state) VALUES (:number, :store, 'new')"), values)
            order = connection.execute(text("SELECT entity_id FROM sales_order WHERE increment_id = :number"), values).scalar()
            row = {
                "order": order,
                "store": store["store_id"],
                "at": "2001-01-01" if number == "AI-TEST-3" else time.strftime("%Y-%m-%d"),
                "parent": None,
            }
            for product in products:
                connection.execute(item, {**row, "product": product})
            parent = connection.execute(text("SELECT MIN(item_id) FROM sales_order_item WHERE order_id = :order"), row).scalar()
            connection.execute(item, {**row, "product": child, "parent": parent})
    yield a, b, c, d, child
    with engine.begin() as connection:
        for sql in clean:
            connection.execute(text(sql))


def test_products_of_the_same_orders_the_most_frequent_first(shop, store, orders):
    a, b, c, d, child = orders
    together = BoughtTogether(shop)
    found = together.of([a, c, 999999999], store, 50)
    assert found[a][0] == b and c in found[a]
    assert d not in found[a] and child not in found[a]  # an old order, and a variant of a configurable product
    assert {a, b} <= set(found[c]) and found[999999999] == []


def test_orders_are_read_once_for_any_number_of_products(shop, store, orders):
    together = BoughtTogether(shop)
    seen = []
    shop.db.watch = seen.append
    together.of([1], store), together.of(list(range(1, 100)), store)
    shop.db.watch = None
    assert len(seen) == 1


# the shop


def url_of(shop, store, sku):
    id = shop.products.id_of(sku)
    return "/" + shop.urls.of("product", [id], store)[id]


def test_the_product_page_shows_similar_products_without_asking_the_model(shop, store, browser):
    before = shop.meaning.embedded
    page = browser.get(url_of(shop, store, BAG))
    assert page.status_code == 200 and "<h2>Similar products</h2>" in page.text
    assert shop.meaning.embedded == before


def test_similar_products_add_a_few_queries_to_a_product_page_however_many_they_are(shop, store, browser):
    plain = TestClient(create_app(shop, Settings()), follow_redirects=False)
    added = []
    for sku in (BAG, "24-WB04"):
        address = url_of(shop, store, sku)
        counts = []
        for client in (plain, browser):
            client.get(address)
            seen = []
            shop.db.watch = seen.append
            client.get(address)
            shop.db.watch = None
            counts.append(len(seen))
        added.append(counts[1] - counts[0])
    assert all(0 < count <= 12 for count in added), added  # the cards of twelve products, read together


def test_the_api_gives_similar_products_and_products_by_meaning(shop, store, browser):
    product = browser.get(f"/api/products/{BAG}").json()
    assert len(product["similar"]) == 6 and all(one["url"] and one["price"]["final"] for one in product["similar"])
    assert "bought_together" in product
    found = browser.get("/api/meaning", params={"q": "duffle bag", "size": 3}).json()
    assert 1 <= len(found) <= 3 and found[0]["sku"]
    assert browser.get("/api/meaning", params={"q": ""}).status_code == 422


def test_the_search_page_adds_products_close_in_meaning_once(shop, store, browser):
    page = browser.get("/catalogsearch/result/", params={"q": "duffle bag"})
    assert "<h2>Close in meaning</h2>" in page.text
    listed, meant = page.text.split("<h2>Close in meaning</h2>")
    for card in shop.meaning.find("duffle bag", store, 3):
        name = names(shop, store, [card])[0]
        assert name in meant and name not in listed
    assert "Close in meaning" not in browser.get("/catalogsearch/result/", params={"q": "duffle bag", "p": 2}).text


def test_without_the_setting_the_shop_does_not_touch_ai(shop, store):
    browser = TestClient(create_app(shop, Settings()), follow_redirects=False)
    assert "Similar products" not in browser.get(url_of(shop, store, BAG)).text
    assert browser.get(f"/api/products/{BAG}").json()["similar"] == []
    assert browser.get("/api/meaning", params={"q": "bag"}).status_code == 404


def test_a_page_does_not_wait_while_the_catalog_is_learned(shop, store):
    go = threading.Event()

    class Slow(FakeMeaning):
        def learn(self, store, before=None):
            go.wait(20)
            return super().learn(store, before)

    slow = Magento(shop.db, KEY, search_server=FakeSearch, meaning=Slow)
    browser = TestClient(create_app(slow, Settings(ai=True)), follow_redirects=False)
    address = url_of(shop, store, BAG)
    began = time.perf_counter()
    assert "Similar products" not in browser.get(address).text and time.perf_counter() - began < 10
    go.set()
    for _ in range(100):
        if slow.meaning.ready(store):
            break
        time.sleep(0.1)
    assert "Similar products" in browser.get(address).text
