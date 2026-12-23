"""
Reads the same things from a MySQL and a Postgres (PostGento) database and
compares the results. Both must hold the same store, e.g. Magento with its
sample data installed on each, or a MySQL store copied with
`bin/magento postgento:migrate`.

    TEST_MYSQL_URL=mysql+pymysql://user:password@host:3306/magento \
    TEST_POSTGRES_URL=postgresql+psycopg2://user:password@host:5432/magento \
    pytest tests/test_postgres.py

Skipped when they are not set. The tests that write (the importer, saving
through a model) also need TEST_WRITE=1: use throwaway databases for them.
"""
import csv
import importlib
import json
import os
import subprocess
import sys

import pytest
from sqlalchemy import MetaData, create_engine, inspect, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import sessionmaker

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from utils import dialect, eav  # noqa: E402,F401

URLS = {"mysql": os.getenv("TEST_MYSQL_URL"), "postgres": os.getenv("TEST_POSTGRES_URL")}

pytestmark = pytest.mark.skipif(not all(URLS.values()), reason="TEST_MYSQL_URL and TEST_POSTGRES_URL are not set")
writes = pytest.mark.skipif(os.getenv("TEST_WRITE") != "1", reason="TEST_WRITE=1 is not set")

MODEL_MODULES = sorted(
    name[:-3] for name in os.listdir(os.path.join(ROOT, "models")) if name.endswith(".py") and name != "__init__.py"
)

DATES = {"created_at", "updated_at"}

# (module, model, columns that differ between two installations of one store:
# dates, random texts, and generated ids nothing else refers to)
SAME_ROWS = [
    ("catalog", "CatalogProductEntity", DATES),
    ("catalog", "CatalogCategoryEntity", DATES),
    ("catalog", "CatalogCategoryProduct", {"entity_id"}),
    ("catalog", "CatalogCategoryProductIndexStore1", set()),
    ("catalog", "CatalogProductSuperLink", {"link_id"}),
    ("catalog", "CatalogProductLink", {"link_id"}),
    ("catalog", "CatalogProductBundleOption", set()),
    ("catalog", "CatalogProductBundleSelection", set()),
    ("catalog", "CatalogProductEntityMediaGallery", set()),
    ("catalog", "CatalogProductIndexPrice", set()),
    ("catalog", "EavAttribute", set()),
    ("catalog", "UrlRewrite", set()),
    ("eav", "EavAttributeOptionValue", set()),
    ("cataloginventory", "CataloginventoryStockItem", set()),
    ("cataloginventory", "CataloginventoryStockStatu", set()),
    ("customer", "CustomerEntity", DATES | {"password_hash", "rp_token", "rp_token_created_at"}),
    ("customer", "CustomerAddressEntity", DATES),
    ("sales", "SalesOrder", DATES | {"protect_code"}),
    ("sales", "SalesOrderItem", DATES),
    ("sales", "SalesOrderAddres", set()),
    ("sales", "SalesOrderPayment", set()),
    ("sales", "SalesOrderStatusHistory", DATES),
    ("sales", "SalesInvoice", DATES),
    ("sales", "SalesInvoiceItem", set()),
    ("sales", "SalesShipment", DATES),
    ("sales", "SalesShipmentItem", set()),
    ("quote", "Quote", DATES),
    ("quote", "QuoteItem", DATES),
    ("review", "Review", DATES),
    ("review", "ReviewDetail", set()),
    ("review", "ReviewEntitySummary", set()),
    ("cms", "CmsPage", {"creation_time", "update_time"}),
    ("cms", "CmsBlock", {"creation_time", "update_time"}),
    ("salesrule", "Salesrule", set()),
    ("store", "Store", set()),
    ("tax", "TaxCalculationRate", set()),
]

# Texts that MySQL and Postgres could treat differently: a repeated SKU (the
# last row wins), a decimal in an integer column, other alphabets, quotes.
IMPORT_ROWS = [
    {"sku": "PYGENTO-PG-1", "name": "Штани \"A\" 50% :x", "price": "9.99", "status": "1.0", "special_from_date": "2026-01-02"},
    {"sku": "PYGENTO-PG-2", "name": "It's\\n 日本", "price": "1.2345675", "status": "2", "description": "<b>text</b>"},
    {"sku": "PYGENTO-PG-1", "name": "Last name", "price": "8", "status": "1", "weight": "0.5"},
    {"sku": "PYGENTO-PG-3", "type_id": "virtual", "name": "Virtual", "special_from_date": "2026-01-02 10:11:12"},
]


@pytest.fixture(scope="module")
def engines():
    result = {name: create_engine(url) for name, url in URLS.items()}
    assert result["mysql"].dialect.name == "mysql"
    assert result["postgres"].dialect.name == "postgresql"
    return result


@pytest.fixture(scope="module")
def table_columns(engines):
    """database -> table -> names of its columns"""
    result = {}
    for name, engine in engines.items():
        inspector = inspect(engine)
        result[name] = {t: {c["name"] for c in inspector.get_columns(t)} for t in inspector.get_table_names()}
    return result


def _on_both(engines, read):
    """Calls read(session) for each database: the MySQL and the Postgres result."""
    results = []
    for name in ("mysql", "postgres"):
        with sessionmaker(bind=engines[name])() as session:
            results.append(read(session))
    return results


@pytest.mark.parametrize("module_name", MODEL_MODULES)
def test_every_model_reads_its_first_row(engines, table_columns, module_name):
    base = getattr(importlib.import_module(f"models.{module_name}"), "Base")
    checked = 0
    for mapper in base.registry.mappers:
        table = mapper.local_table
        present = {name: table.name in columns for name, columns in table_columns.items()}
        assert present["mysql"] == present["postgres"], f"{table.name} exists in one database only: {present}"
        if not present["mysql"]:
            continue  # a table of Adobe Commerce or of an extension

        missing = {name: set(table.columns.keys()) - columns[table.name] for name, columns in table_columns.items()}
        assert missing["mysql"] == missing["postgres"], f"{table.name}: {missing}"
        if missing["mysql"]:
            continue  # a column of another Magento version, the model works on neither database

        _on_both(engines, lambda session: session.query(mapper.class_).first())
        checked += 1
    if not checked:
        pytest.skip("this store has no table of these models")


@pytest.mark.parametrize("module_name,model_name,differing", SAME_ROWS, ids=[row[1] for row in SAME_ROWS])
def test_models_return_the_same_rows(engines, module_name, model_name, differing):
    model = getattr(importlib.import_module(f"models.{module_name}"), model_name)
    names = [attr.key for attr in inspect(model).column_attrs if attr.key not in differing]

    def read(session):
        # repr() also compares the types: 1 is not True and not Decimal("1")
        return sorted(repr([(name, getattr(row, name)) for name in names]) for row in session.query(model))

    from_mysql, from_postgres = _on_both(engines, read)
    assert from_mysql, "nothing to compare"
    assert from_mysql == from_postgres


@pytest.mark.parametrize("flatten,entity_type_id,table_name,tables", [
    (eav.flatten_products, eav.PRODUCT_ENTITY_TYPE_ID, "catalog_product_entity", eav.PRODUCT_VALUE_TABLES),
    (
        lambda conn, metadata, ids, codes: {i: eav.flatten_category(conn, metadata, i, codes) for i in ids},
        eav.CATEGORY_ENTITY_TYPE_ID, "catalog_category_entity", eav.CATEGORY_VALUE_TABLES,
    ),
], ids=["products", "categories"])
def test_all_attributes_of_all_entities(engines, flatten, entity_type_id, table_name, tables):
    def read(session):
        conn = session.connection()
        metadata = MetaData()
        metadata.reflect(bind=conn, only=[table_name, "eav_attribute", *tables.values()])
        # Attribute ids can differ between two installations
        eav._attribute_id_cache.clear()
        attribute = metadata.tables["eav_attribute"]
        codes = conn.execute(
            select(attribute.c.attribute_code).where(attribute.c.entity_type_id == entity_type_id)
        ).scalars().all()
        ids = conn.execute(select(metadata.tables[table_name].c.entity_id)).scalars().all()
        return flatten(conn, metadata, ids, codes)

    try:
        from_mysql, from_postgres = _on_both(engines, read)
    finally:
        eav._attribute_id_cache.clear()
    assert any(from_mysql.values()), "nothing to compare"
    assert from_mysql == from_postgres


def test_product_relationships(engines):
    from models.catalog import CatalogProductEntity as Product
    from models.catalog import EavAttribute

    def read(session):
        codes = dict(session.query(EavAttribute.attribute_id, EavAttribute.attribute_code).all())
        result = {}
        for product in session.query(Product).order_by(Product.entity_id.desc()).limit(50):
            values = {
                (codes[value.attribute_id], value.store_id): value.value
                for kind in ("varchar", "intager", "text", "decimal", "datetime")
                for value in getattr(product, kind)
            }
            result[product.sku] = (values, sorted(image.value for image in product.gallery))
        return result

    from_mysql, from_postgres = _on_both(engines, read)
    assert from_mysql
    assert from_mysql == from_postgres


def test_sku_is_found_in_any_case(engines):
    from models.catalog import CatalogProductEntity as Product

    def read(session):
        sku = next(sku for sku, in session.query(Product.sku).order_by(Product.entity_id) if sku.lower() != sku)
        return [
            session.query(Product.entity_id).filter(condition).all()
            for condition in (Product.sku == sku.lower(), Product.sku.in_([sku.lower()]), Product.sku.like(sku.lower()[:-1] + "%"))
        ]

    from_mysql, from_postgres = _on_both(engines, read)
    assert all(from_mysql)
    assert [sorted(rows) for rows in from_mysql] == [sorted(rows) for rows in from_postgres]


def _run(name, *args):
    """Runs Python with PyGento's settings for one of the two databases."""
    url = make_url(URLS[name])
    settings = {
        "DB_DRIVER": name,
        "DB_HOST": url.host,
        "DB_PORT": str(url.port or {"mysql": 3306, "postgres": 5432}[name]),
        "DB_NAME": url.database,
        "DB_USER": url.username,
        "DB_PASSWORD": url.password or "",
        "MAGENTO_EDITION": "community",
    }
    result = subprocess.run(
        [sys.executable, *args], env={**os.environ, **settings}, cwd=ROOT, capture_output=True, text=True
    )
    assert result.returncode == 0, result.stderr
    return result.stdout


ANSWERS = """
import json, sys
from fastapi.testclient import TestClient
import app, test_fastapi

def get(client, url):
    response = client.get(url)
    return [response.status_code, response.text]

storefront, api = TestClient(app.app), TestClient(test_fastapi.app)
answers = {url: get(storefront, url) for url in json.loads(sys.argv[1])}
for url in ("/products?limit=100", "/products?limit=20&with_attributes=true&store_id=0"):
    answer = api.get(url).json()
    answer.pop("timing")
    for product in answer["products"]:
        assert product.pop("created_at") and product.pop("updated_at")
    answers[url] = answer
print(json.dumps(answers))
"""


def test_servers_give_the_same_answers(engines):
    from models.catalog import CatalogCategoryEntity, CatalogProductEntity

    with sessionmaker(bind=engines["mysql"])() as session:
        categories = [i for i, in session.query(CatalogCategoryEntity.entity_id)]
        products = [i for i, in session.query(CatalogProductEntity.entity_id).order_by(CatalogProductEntity.entity_id)]
    urls = ["/", "/category/999999999", "/product/999999999", "/category/abc"]
    urls += [f"/category/{i}?page={page}" for i in categories for page in (1, 2)]
    urls += [f"/product/{i}" for i in products[:: max(1, len(products) // 100)]]

    from_mysql, from_postgres = (json.loads(_run(name, "-c", ANSWERS, json.dumps(urls))) for name in ("mysql", "postgres"))
    assert len(from_mysql) == len(urls) + 2
    assert from_mysql == from_postgres


def _imported(engine):
    """sku -> its type and attribute values"""
    tables = eav.PRODUCT_VALUE_TABLES.values()
    result = {}
    with engine.connect() as conn:
        for sku, entity_id, type_id in conn.execute(
            text("SELECT sku, entity_id, type_id FROM catalog_product_entity WHERE sku LIKE 'PYGENTO-PG-%'")
        ).fetchall():
            rows = [
                tuple(row)
                for table in tables
                for row in conn.execute(
                    text(
                        f"SELECT a.attribute_code, v.store_id, v.value FROM {table} v"
                        " JOIN eav_attribute a ON a.attribute_id = v.attribute_id WHERE v.entity_id = :id"
                    ),
                    {"id": entity_id},
                )
            ]
            assert sku not in result, "the product was created twice"
            result[sku] = (type_id, sorted(rows, key=repr))
    return result


def _delete_imported(engine):
    with engine.begin() as conn:
        conn.execute(text("DELETE FROM catalog_product_entity WHERE sku LIKE 'PYGENTO-PG-%'"))


@writes
@pytest.mark.parametrize("batch_size", ["2", "500"])
def test_import_writes_the_same_rows(engines, tmp_path, batch_size):
    path = tmp_path / "products.csv"
    fields = ["sku", "type_id", "name", "description", "price", "weight", "status", "special_from_date"]

    def import_rows(name, rows):
        with open(path, "w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fields)
            writer.writeheader()
            writer.writerows(rows)
        output = _run(name, "import_products.py", str(path), "--batch-size", batch_size)
        return [line for line in output.splitlines() if line.startswith(("Rows", "Products", "EAV"))]

    changed = [{**row, "name": row["name"] + " 2", "status": "2"} for row in IMPORT_ROWS]
    changed.append({"sku": "PYGENTO-PG-4", "name": "New", "status": "1"})
    results = {}
    try:
        for name, engine in engines.items():
            _delete_imported(engine)
            created = import_rows(name, IMPORT_ROWS), _imported(engine)
            updated = import_rows(name, changed), _imported(engine)
            results[name] = created, updated
    finally:
        for engine in engines.values():
            _delete_imported(engine)

    (created_output, created_rows), (updated_output, updated_rows) = results["mysql"]
    assert "3 created, 0 updated" in created_output[1]
    assert "1 created, 3 updated" in updated_output[1]
    assert len(created_rows) == 3 and len(updated_rows) == 4
    assert ("name", 0, "Last name") in created_rows["PYGENTO-PG-1"][1]
    assert ("name", 0, "Last name 2") in updated_rows["PYGENTO-PG-1"][1]
    assert results["mysql"] == results["postgres"]


@writes
def test_save_and_delete_through_a_model(engines):
    from models.catalog import CatalogProductEntity as Product

    def write(session):
        product = Product(sku="PYGENTO-PG-MODEL", attribute_set_id=4)
        session.add(product)
        session.commit()
        saved = product.entity_id > 0, product.type_id, product.has_options, product.created_at is not None

        product.type_id = "virtual"
        session.commit()
        changed = session.query(Product.type_id).filter(Product.sku == "PYGENTO-PG-MODEL").all()

        session.delete(product)
        session.commit()
        return saved, changed, session.query(Product).filter(Product.sku == "PYGENTO-PG-MODEL").count()

    from_mysql, from_postgres = _on_both(engines, write)
    assert from_mysql == ((True, "simple", 0, True), [("virtual",)], 0)
    assert from_mysql == from_postgres
