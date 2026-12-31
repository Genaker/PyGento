"""Every SQLAlchemy model against a real Magento database: its table, its columns, a row and its relations.

DB_DRIVER=mysql pytest tests/test_models_on_database.py
DB_DRIVER=postgres DB_PORT=5432 pytest tests/test_models_on_database.py
"""

import importlib
import os

import pytest
from sqlalchemy import inspect
from sqlalchemy.orm import sessionmaker

from tests.conftest import skip_unless_db_reachable

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# Tables of extensions that are not part of Magento itself; a store without them is fine.
EXTENSIONS = ("adobe_", "amazon_", "email_", "inventory_", "klarna_", "msp_tfa_", "scconnector_", "signifyd_", "vertex_", "yotpo_")


def models():
    """Every mapped class of models/*.py, with the module it is written in."""
    found = []
    for name in sorted(os.listdir(os.path.join(ROOT, "models"))):
        if name.endswith(".py") and name != "__init__.py":
            module = importlib.import_module(f"models.{name[:-3]}")
            found += [
                one
                for one in vars(module).values()
                if isinstance(one, type) and hasattr(one, "__table__") and one.__module__ == module.__name__
            ]
    return found


def name_of(model):
    return f"{model.__module__}.{model.__name__}"


@pytest.fixture(scope="module")
def tables(engine):
    skip_unless_db_reachable(engine)
    inspector = inspect(engine)
    return {table: {column["name"] for column in inspector.get_columns(table)} for table in inspector.get_table_names()}


@pytest.fixture(scope="module")
def stored(tables):
    """The models whose table this store has."""
    return [model for model in models() if model.__table__.name in tables]


@pytest.fixture
def session(engine):
    skip_unless_db_reachable(engine)
    with sessionmaker(bind=engine)() as session:
        yield session


def test_only_tables_of_extensions_are_missing(tables):
    missing = sorted({model.__table__.name for model in models()} - set(tables))

    assert [table for table in missing if not table.startswith(EXTENSIONS)] == []


def test_most_models_have_their_table(stored):
    assert len(stored) > 450


def test_every_column_of_a_model_is_in_its_table(stored, tables):
    unknown = {
        name_of(model): sorted(column.name for column in model.__table__.columns if column.name not in tables[model.__table__.name])
        for model in stored
    }

    assert {name: columns for name, columns in unknown.items() if columns} == {}


def test_every_model_reads_a_row(stored, session):
    failed = {}
    for model in stored:
        try:
            session.query(model).first()
        except Exception as error:  # noqa: BLE001 -- every model is tried, the report names all that fail
            session.rollback()
            failed[name_of(model)] = str(error)[:200]

    assert failed == {}


def test_every_relation_of_a_row_loads(stored, session):
    failed, loaded = {}, 0
    for model in stored:
        row = session.query(model).first()
        for relation in model.__mapper__.relationships if row is not None else ():
            try:
                related = getattr(row, relation.key)
                list(related) if relation.uselist else related
                loaded += 1
            except Exception as error:  # noqa: BLE001
                session.rollback()
                failed[f"{name_of(model)}.{relation.key}"] = str(error)[:200]

    assert failed == {}
    assert loaded > 300


def test_a_product_has_its_values_websites_and_pictures(session, magento):
    from models.catalog import CatalogProductEntity, EavAttribute

    name = session.query(EavAttribute).filter_by(attribute_code="name", entity_type_id=4).one()
    product = session.query(CatalogProductEntity).filter_by(type_id="configurable").order_by(CatalogProductEntity.entity_id).first()
    expected = magento.db.one(
        "SELECT value FROM catalog_product_entity_varchar WHERE entity_id = :id AND attribute_id = :name AND store_id = 0",
        id=product.entity_id,
        name=name.attribute_id,
    )

    assert expected["value"] in [value.value for value in product.varchar if value.attribute_id == name.attribute_id]
    assert [website.code for website in product.websites] == ["base"]
    assert len(product.gallery) > 0


def test_the_values_of_many_products_load_together(session, engine):
    from sqlalchemy import event
    from sqlalchemy.orm import selectinload

    from models.catalog import CatalogProductEntity as Product

    queries = []
    event.listen(engine, "before_cursor_execute", lambda *call: queries.append(call[2]))
    relations = (Product.varchar, Product.decimal, Product.intager, Product.text, Product.datetime)

    products = session.query(Product).order_by(Product.entity_id).limit(24).options(*map(selectinload, relations)).all()
    names = [len(product.varchar) for product in products]

    assert len(products) == 24 and min(names) > 0
    assert len(queries) == 6, "the products and one query for each of the five value tables"


def test_a_sku_and_an_email_are_found_in_any_case(session):
    from models.catalog import CatalogProductEntity as Product
    from models.customer import CustomerEntity as Customer

    sku = next(sku for (sku,) in session.query(Product.sku).order_by(Product.entity_id) if sku.lower() != sku)
    email = session.query(Customer.email).order_by(Customer.entity_id).first()[0]

    assert session.query(Product).filter(Product.sku == sku.lower()).one().sku == sku
    assert [product.sku for product in session.query(Product).filter(Product.sku.in_([sku.lower()]))] == [sku]
    assert session.query(Customer).filter(Customer.email == email.upper()).count() == 1


def test_every_column_that_ignores_case_in_postgres_does_so_in_its_model(stored, engine):
    if engine.dialect.name != "postgresql":
        pytest.skip("Postgres only")
    from sqlalchemy import text
    from sqlalchemy.dialects.postgresql import CITEXT

    with engine.connect() as connection:
        rows = connection.execute(text("SELECT table_name, column_name FROM information_schema.columns WHERE udt_name = 'citext'"))
        in_database = {tuple(row) for row in rows}
    plain = sorted({(model.__table__.name, column.name) for model in stored for column in model.__table__.columns
                    if (model.__table__.name, column.name) in in_database
                    and not isinstance(column.type.dialect_impl(engine.dialect), CITEXT)})  # fmt: skip

    assert in_database and plain == []


def test_a_variant_knows_its_configurable_product(session, magento):
    from models.catalog import CatalogProductSuperLink

    link = session.query(CatalogProductSuperLink).order_by(CatalogProductSuperLink.link_id).first()

    assert link.parent.type_id == "configurable"
    assert link.product.type_id == "simple"
    assert link.parent.entity_id in [parent.entity_id for parent in link.product.parents]


def test_an_order_item_address_and_payment_belong_to_their_order(session):
    from models.sales import SalesOrderAddres, SalesOrderItem, SalesOrderPayment

    item = session.query(SalesOrderItem).order_by(SalesOrderItem.item_id).first()
    if item is None:
        pytest.skip("No orders in this store.")
    address = session.query(SalesOrderAddres).filter_by(parent_id=item.order_id, address_type="billing").one()
    payment = session.query(SalesOrderPayment).filter_by(parent_id=item.order_id).one()

    assert item.order.increment_id
    assert address.parent is item.order
    assert payment.parent is item.order
    assert item.order.store.code


def test_a_model_writes_and_the_change_is_read_back(session):
    from models.cms import CmsBlock

    try:
        session.add(CmsBlock(title="PyGento model test", identifier="pygento-model-test", content="<p>text</p>", is_active=1))
        session.flush()
        block = session.query(CmsBlock).filter_by(identifier="pygento-model-test").one()
        block.title = "Changed"
        session.flush()
        session.expire_all()

        assert session.query(CmsBlock).filter_by(identifier="pygento-model-test").one().title == "Changed"
        assert block.block_id > 0
    finally:
        session.rollback()
