from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal
from zoneinfo import ZoneInfo

from pygento.feature import Feature


def money(value):
    return float(Decimal(value).quantize(Decimal("0.01"), ROUND_HALF_UP))


class Prices(Feature):
    """Prices of the store's website and of the visitor's customer group, from Magento's price index."""

    def index(self, ids, store):
        """id => {price, final_price, min_price, max_price}"""
        if not ids:
            return {}
        return {row["entity_id"]: row for row in self.db.select(
            """SELECT entity_id, price, final_price, min_price, max_price FROM catalog_product_index_price
               WHERE entity_id IN :ids AND website_id = :website AND customer_group_id = :group""",
            ids=ids, website=store["website_id"], group=store["customer_group_id"])}

    def without_old_rules(self, ids, store):
        """id => the final price of today, only for products whose price in the index is not good any more.

        Magento's cron saves the prices of catalog rules for yesterday, today and tomorrow. When it did not run, the index
        still has the discount and Magento itself does not give it any more.
        """
        if not ids:
            return {}
        today = datetime.now(ZoneInfo(self.config("general/locale/timezone", store, "America/Los_Angeles"))).date()
        rows = self.db.select(
            """SELECT r.product_id AS id, p.price FROM catalogrule_product_price r
               JOIN catalog_product_index_price p ON p.entity_id = r.product_id AND p.website_id = r.website_id AND p.customer_group_id = r.customer_group_id
               WHERE r.product_id IN :ids AND r.website_id = :website AND r.customer_group_id = :group
               GROUP BY r.product_id, p.price HAVING MAX(r.rule_date) < :today""",
            ids=ids, website=store["website_id"], group=store["customer_group_id"], today=today)
        if not rows:
            return {}
        old = [row["id"] for row in rows]
        values = self.magento.attributes.values(old, ("special_price", "special_from_date", "special_to_date"), store["store_id"])
        tiers = self.tiers(old, store)
        found = {}
        for row in rows:
            own = values[row["id"]]
            prices = [float(row["price"])] + [tier["price"] for tier in tiers.get(row["id"], []) if tier["quantity"] <= 1]
            begins, ends = own.get("special_from_date"), own.get("special_to_date")
            if own.get("special_price") and (not begins or begins[:10] <= str(today)) and (not ends or ends[:10] >= str(today)):
                prices.append(float(own["special_price"]))
            found[row["id"]] = min(prices)
        return found

    def tiers(self, ids, store):
        """id => [{quantity, price, percent}] from the smallest quantity; `percent` is None for a price in money"""
        if not ids:
            return {}
        found = {}
        for row in self.db.select(
            """SELECT t.entity_id, t.qty, t.value, t.percentage_value, p.price FROM catalog_product_entity_tier_price t
               LEFT JOIN catalog_product_index_price p ON p.entity_id = t.entity_id AND p.website_id = :website AND p.customer_group_id = :group
               WHERE t.entity_id IN :ids AND t.website_id IN (0, :website) AND (t.all_groups = 1 OR t.customer_group_id = :group)
               ORDER BY t.qty, t.value_id""", ids=ids, website=store["website_id"], group=store["customer_group_id"]):
            percent = float(row["percentage_value"] or 0) or None
            price = money((row["price"] or 0) * (100 - row["percentage_value"]) / 100 if percent else row["value"])
            tiers = found.setdefault(row["entity_id"], {})
            quantity = float(row["qty"])
            # one for the group and one for everybody: the lower one counts
            if quantity not in tiers or price < tiers[quantity]["price"]:
                tiers[quantity] = {"quantity": quantity, "price": price, "percent": percent}
        return {id: list(tiers.values()) for id, tiers in found.items()}
