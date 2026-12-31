import json

from pygento.errors import NotAnswered
from pygento.feature import Feature

SYMBOLS = {"USD": "$", "EUR": "€", "GBP": "£", "UAH": "UAH", "JPY": "¥", "CAD": "CA$", "AUD": "A$", "PLN": "PLN", "CHF": "CHF"}


class Stores(Feature):
    """Store views and the settings of the admin."""

    def all(self):
        rows = self.db.remember("stores", lambda: self.db.select(
            """SELECT s.store_id, s.website_id, s.group_id, s.code, s.name, s.sort_order, g.root_category_id, g.default_store_id,
                      g.code AS group_code, g.name AS group_name, w.code AS website_code, w.name AS website_name,
                      w.default_group_id, w.is_default
               FROM store s JOIN store_group g ON g.group_id = s.group_id JOIN store_website w ON w.website_id = s.website_id
               WHERE s.is_active = 1 AND s.store_id > 0 ORDER BY s.sort_order, s.name"""))
        return [{**row, "customer_group_id": 0} for row in rows]

    def get(self, code=None):
        """A store view by its code, the default one without it; None when there is no such."""
        for store in self.all():
            is_default = store["is_default"] and store["group_id"] == store["default_group_id"] and store["store_id"] == store["default_store_id"]
            if store["code"] == code if code else is_default:
                return store

    def config(self, path, store, default=None):
        """A setting of the store view, else of its website, else the default one. Settings of app/etc/env.php are not seen."""
        settings = self.db.remember("config", self._settings)
        for scope in (("stores", store["store_id"]), ("websites", store["website_id"]), ("default", 0)):
            if (scope, path) in settings:
                return settings[scope, path]
        return default

    def _settings(self):
        return {((row["scope"], row["scope_id"]), row["path"]): row["value"]
                for row in self.db.select("SELECT scope, scope_id, path, value FROM core_config_data")}

    def currency(self, store):
        """What the prices are shown in. Converted prices and prices with tax are not worked out."""
        base = self.config("currency/options/base", store, "USD")
        if self.config("currency/options/default", store, "USD") != base:
            raise NotAnswered("converted prices")
        if self.config("tax/display/type", store, "1") != "1" or self.is_on("tax/calculation/price_includes_tax", store):
            raise NotAnswered("prices with tax")
        return base

    def symbol(self, code, store):
        own = json.loads(self.config("currency/options/customsymbol", store) or "{}") or {}
        return own.get(code) or SYMBOLS.get(code, code)

    def rates(self, base):
        return {row["currency_to"]: float(row["rate"]) for row in self.db.select(
            "SELECT currency_to, rate FROM directory_currency_rate WHERE currency_from = :base", base=base)}
