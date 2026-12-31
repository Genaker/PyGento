"""The same questions to a real Magento and to PyGento on one database: the answers must be the same by value.

    MAGENTO_GRAPHQL_URL=http://127.0.0.1:8080/graphql pytest tests/test_same_as_magento.py

The order of the fields does not count, 34 and 34.0 are one number, and a number is never a text.
MAX: how many products to ask about (80).
"""
import html
import json
import math
import os
from concurrent.futures import ThreadPoolExecutor

import pytest
import urllib3

from pygento.graphql.server import GraphQL
from pygento.graphql.views import uid

URL = os.getenv("MAGENTO_GRAPHQL_URL")
pytestmark = pytest.mark.skipif(not URL, reason="MAGENTO_GRAPHQL_URL is not set")

RANGE = "{ regular_price { value currency } final_price { value currency } discount { amount_off percent_off } }"
PRICE = f"price_range {{ minimum_price {RANGE} maximum_price {RANGE} }} price_tiers {{ quantity final_price {{ value }} discount {{ amount_off percent_off }} }}"
CARD = f"__typename uid sku name url_key url_suffix stock_status rating_summary review_count small_image {{ url label }} {PRICE}"
PAGE = f"""{CARD} meta_title meta_description meta_keyword short_description {{ html }} description {{ html }}
  media_gallery {{ url label position disabled }} categories {{ uid name url_path breadcrumbs {{ category_uid category_name }} }}
  reviews {{ items {{ nickname summary text average_rating created_at }} }}
  related_products {{ {CARD} }} upsell_products {{ {CARD} }} crosssell_products {{ {CARD} }}
  ... on ConfigurableProduct {{ configurable_options {{ uid attribute_code label position values {{ uid label swatch_data {{ value }} }} }}
    variants {{ attributes {{ code uid label }} product {{ sku name stock_status small_image {{ url label }} {PRICE} }} }} }}
  ... on GroupedProduct {{ items {{ product {{ {CARD} }} }} }}"""
PRODUCT = f"query($sku: String) {{ products(filter: {{sku: {{eq: $sku}}}}) {{ total_count items {{ {PAGE} }} }} }}"
LIST = f"""query($search: String, $filter: ProductAttributeFilterInput, $page: Int = 1, $size: Int = 24, $sort: ProductAttributeSortInput) {{
  products(search: $search, filter: $filter, currentPage: $page, pageSize: $size, sort: $sort) {{ total_count page_info {{ current_page page_size total_pages }}
  items {{ {CARD} }} aggregations {{ attribute_code label count position options {{ label value count }} }} sort_fields {{ default options {{ label value }} }} }} }}"""
TREE = "uid name level position path url_path url_key url_suffix display_mode is_anchor meta_title meta_description product_count children_count breadcrumbs { category_uid category_name }"
CATEGORY = f"query($id: String) {{ categoryList(filters: {{category_uid: {{eq: $id}}}}) {{ {TREE} children {{ {TREE} children {{ uid name }} }} }} }}"
ROUTE = "query($url: String!) { route(url: $url) { __typename relative_url redirect_code type ... on ProductInterface { sku name } ... on CategoryTree { uid } ... on CmsPage { identifier title } } }"
SHOP = """{ storeConfig { store_code store_name locale root_category_uid base_currency_code welcome website_name }
  availableStores { store_code store_name is_default_store store_group_code } cmsPage(identifier: "home") { identifier title page_layout content_heading meta_title }
  currency { base_currency_code base_currency_symbol default_display_currency_code available_currency_codes exchange_rates { currency_to rate } } }"""


@pytest.fixture(scope="module")
def ask(magento):
    graphql, http = GraphQL(magento), urllib3.PoolManager(maxsize=4, timeout=60)

    def both(query, variables=None):
        body = {"query": query, "variables": variables or {}}
        theirs = json.loads(http.request("POST", URL, body=json.dumps(body), headers={"content-type": "application/json"}).data)
        return theirs, graphql.answer(body)

    def compare(questions):
        """Every question to both, four at a time"""
        assert questions
        with ThreadPoolExecutor(4) as pool:
            answers = list(pool.map(lambda one: both(*one), questions))
        problems, refused = [], []
        for (_, variables), (theirs, ours) in zip(questions, answers):
            assert "data" in theirs and "errors" not in theirs, (variables, theirs["errors"])
            if "errors" in ours:
                refused.append((variables, ours["errors"]))
            else:
                problems += [f"{variables} {one}" for one in differences(theirs["data"], ours["data"])]
        assert not problems, f"{len(problems)} differences:\n" + "\n".join(problems[:40])
        assert not refused, f"{len(refused)} not answered:\n" + "\n".join(map(str, refused[:20]))
    return compare


def differences(theirs, ours, path=""):
    if isinstance(theirs, dict) and isinstance(ours, dict):
        return [one for key in theirs for one in differences(theirs[key], ours.get(key), f"{path}.{key}")]
    if isinstance(theirs, list) and isinstance(ours, list):
        if path.endswith("aggregations"):
            theirs, ours = known_filters(theirs), known_filters(ours)
        if path.endswith("reviews.items"):  # two of one second have no order
            theirs, ours = (sorted(some, key=lambda one: (one["created_at"], one["text"]), reverse=True) for some in (theirs, ours))
        if path.endswith((".configurable_options", ".attributes")):  # so do size and color: Magento leaves it to the database
            theirs, ours = (sorted(some, key=lambda one: one["uid"]) for some in (theirs, ours))
        if len(theirs) != len(ours):
            return [f"{path}: {len(theirs)} in Magento, {len(ours)} here"]
        return [one for number, pair in enumerate(zip(theirs, ours)) for one in differences(*pair, f"{path}[{number}]")]
    numbers = [isinstance(one, (int, float)) and not isinstance(one, bool) for one in (theirs, ours)]
    if all(numbers) and math.isclose(theirs, ours, abs_tol=0.0001):
        return []
    # some versions of Magento give a name with "&trade;", others with the sign
    if isinstance(theirs, str) and isinstance(ours, str) and html.unescape(theirs) == html.unescape(ours):
        return []
    return [] if theirs == ours else [f"{path}: {theirs!r} in Magento, {ours!r} here"]


def known_filters(filters):
    """Filters without what differs from one Magento to another, or changes from one request to the next in the same one"""
    found = []
    for one in sorted(filters, key=lambda one: one["attribute_code"]):
        # Of two options with one place the database decides which is first. Magento also adds the options of another
        # attribute with the same code, "gender" of the customers: they have no products.
        options = sorted((option for option in one["options"] if option["count"]), key=lambda option: option["value"])
        found.append({**one, "position": one["position"] or 0, "count": len(options), "options": options})
    return found


def test_products(ask, magento):
    skus = [row["sku"] for row in magento.db.select(
        f"""SELECT e.sku FROM catalog_product_entity e
            JOIN {magento.categories.index_table(magento.stores.get())} i ON i.product_id = e.entity_id AND i.category_id = 2
            WHERE i.visibility IN (2, 4) AND e.type_id IN ('simple', 'virtual', 'configurable', 'grouped') ORDER BY e.type_id, e.entity_id""")]
    step = max(1, len(skus) // int(os.getenv("MAX", "80")))
    ask([(PRODUCT, {"sku": sku}) for sku in skus[::step]])


def test_lists_with_filters_sorting_and_pages(ask, magento):
    store = magento.stores.get()
    categories = [row["category_id"] for row in magento.db.select(
        f"SELECT category_id FROM {magento.categories.index_table(store)} WHERE store_id = :store AND visibility IN (2, 4) GROUP BY category_id HAVING COUNT(*) > 3 ORDER BY category_id",
        store=store["store_id"]) if row["category_id"] != store["root_category_id"]]
    questions = [{"filter": {"category_uid": {"eq": uid(id)}}} for id in categories]
    category = questions[-1]["filter"]
    for field in ("position", "name", "price"):
        questions += [{"filter": category, "sort": {field: direction}, "size": 7} for direction in ("ASC", "DESC")]
    questions += [{"filter": category, "size": 5, "page": 2}, {"filter": {**category, "price": {"from": "20", "to": "45"}}}]
    for one in magento.search.find(store, categories=[categories[-1]], with_filters=True)["filters"][:8]:
        if one["code"] not in ("price", "category_uid"):
            questions.append({"filter": {**category, one["code"]: {"in": [option["value"] for option in one["options"][:2]]}}})
    ask([(LIST, one) for one in questions])


def test_searches(ask):
    ask([(LIST, {"search": text, "size": 10}) for text in ("jacket", "yoga", "bag", "blue shirt", "MH01", "tank for women")])


def test_categories_and_urls(ask, magento):
    ids = [row["entity_id"] for row in magento.db.select("SELECT entity_id FROM catalog_category_entity WHERE level > 0 ORDER BY entity_id")]
    urls = [row["request_path"] for row in magento.db.select("SELECT request_path FROM url_rewrite WHERE store_id = 1 ORDER BY url_rewrite_id")]
    ask([(CATEGORY, {"id": uid(id)}) for id in ids]
        + [(ROUTE, {"url": url}) for url in [*urls[::max(1, len(urls) // 40)], "/", "no-such-page", "gear/bags.html?p=2", "gear/bags.html/"]])


def test_shop(ask):
    ask([(SHOP, None)])
