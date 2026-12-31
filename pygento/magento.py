from pygento.ai import BoughtTogether, Meaning
from pygento.attributes import Attributes
from pygento.catalog_search import CatalogSearch, SearchServer
from pygento.categories import Categories
from pygento.cms import Cms
from pygento.customers import Customers
from pygento.database import Database
from pygento.images import Images
from pygento.prices import Prices
from pygento.products import Products
from pygento.reviews import Reviews
from pygento.stock import Stock
from pygento.stores import Stores
from pygento.urls import Urls
from pygento.variants import Variants

FEATURES = {
    "stores": Stores, "attributes": Attributes, "urls": Urls, "categories": Categories, "products": Products,
    "prices": Prices, "stock": Stock, "variants": Variants, "images": Images, "reviews": Reviews,
    "search": CatalogSearch, "search_server": SearchServer, "cms": Cms, "customers": Customers,
    "meaning": Meaning, "bought_together": BoughtTogether,
}


class Magento:
    def __init__(self, db, crypt_key=None, **features):
        """`features`: classes of your own in place of these, Magento(db, prices=MyPrices)"""
        self.db = db
        self.crypt_key = crypt_key
        for name, feature in {**FEATURES, **features}.items():
            setattr(self, name, feature(self))

    @classmethod
    def connect(cls, url=None, **options):
        import os

        from utils.database import db_connection

        if not url and db_connection.is_enterprise_edition():
            raise ValueError("PyGento's GraphQL is for Magento Open Source: Adobe Commerce links its tables in another way")
        db = Database.connect(url or db_connection.get_connection_string(), pool_size=int(os.getenv("DB_POOL", "10")),
                              prepared=os.getenv("DB_PREPARED", "1") != "0")
        return cls(db, os.getenv("MAGENTO_CRYPT_KEY"), **options)
