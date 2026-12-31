"""Magento's features as Python classes, read straight from Magento's database (MySQL, MariaDB or Postgres).

    from pygento import Magento
    magento = Magento.connect()                 # the settings of .env, see utils/database.py
    store = magento.stores.get()                # the default store view, or .get("de")
    magento.products.by_sku(["MH01"], store, {"gallery": {}, "variants": {}})
    magento.search.find(store, categories=[21], sort="price", filters={"color": [49]})
"""
from pygento.errors import NotAnswered
from pygento.magento import Magento

__all__ = ["Magento", "NotAnswered"]
