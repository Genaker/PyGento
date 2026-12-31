from pygento.errors import NotAnswered
from pygento.feature import Feature


class Stock(Feature):
    """What can be bought, from Magento's stock index. For shops with one stock."""

    def check(self):
        def count():
            return self.db.one("SELECT COUNT(*) AS total FROM inventory_stock")["total"] if self.db.has_table("inventory_stock") else 1
        if self.db.remember("stocks", count) > 1:
            raise NotAnswered("several stocks")

    def available(self, ids):
        """The ids that are in stock"""
        self.check()
        if not ids:
            return set()
        return {row["product_id"] for row in self.db.select(
            "SELECT product_id FROM cataloginventory_stock_status WHERE product_id IN :ids AND stock_status = 1", ids=ids)}

    def shows_sold_out(self, store):
        return self.is_on("cataloginventory/options/show_out_of_stock", store)
