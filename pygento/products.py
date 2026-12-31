from pygento.feature import Feature, plain, unique
from pygento.images import ROLES

IN_CATALOG = (2, 4)
LINKS = {"related": 1, "upsell": 4, "crosssell": 5}
ALWAYS = ("name", "status", "visibility")
PARTS = {"attributes", "rating", "tiers", "gallery", "variants", "items", "reviews", "categories", *LINKS}


class Products(Feature):
    """Products the way a shopper sees them, put together from the other features."""

    def by_sku(self, skus, store, parts=None):
        rows = self.db.select("SELECT entity_id FROM catalog_product_entity WHERE sku IN :skus ORDER BY entity_id DESC", skus=unique(skus)) if skus else []
        return self.load([row["entity_id"] for row in rows], store, parts)

    def id_of(self, sku):
        row = self.db.one("SELECT entity_id FROM catalog_product_entity WHERE sku = :sku", sku=sku)
        return row["entity_id"] if row else None

    def get(self, id, store, parts=None):
        return next(iter(self.load([id], store, parts)), None)

    def load(self, ids, store, parts=None, visibilities=IN_CATALOG):
        """The products in the order of `ids`, without those that a shopper cannot see.

        `parts`: what to add to them, see PARTS, and to the products inside:
            {"attributes": {"url_key": {}, "description": {}}, "gallery": {}, "variants": {"attributes": {"small_image": {}}}}
        What is not asked for is not read. All products together take the same number of queries as one.
        `visibilities`: None is any.
        """
        parts = parts or {}
        if set(parts) - PARTS:
            raise ValueError(f"There are no such parts: {set(parts) - PARTS}")
        ids = unique(ids)
        if not ids:
            return []
        values = self.magento.attributes.values(ids, unique([*ALWAYS, *parts.get("attributes", ()), *(ROLES if "gallery" in parts else ())]), store["store_id"])
        prices = self.magento.prices.index(ids, store)
        rows = {row["entity_id"]: row for row in self.db.select(
            """SELECT e.entity_id, e.sku, e.type_id FROM catalog_product_entity e
               JOIN catalog_product_website w ON w.product_id = e.entity_id AND w.website_id = :website
               WHERE e.entity_id IN :ids""", ids=ids, website=store["website_id"])}
        ids = [id for id in ids if id in rows and id in prices and values[id].get("status") == "1"
               and (visibilities is None or int(values[id].get("visibility") or 0) in visibilities)]
        if not ids:
            return []

        available = self.magento.stock.available(ids)
        reviews = self.magento.reviews.summary(ids, store) if "rating" in parts else {}
        tiers = self.magento.prices.tiers(ids, store) if "tiers" in parts else {}
        products = [self._product(rows[id], values[id], prices[id], id in available, tiers.get(id, []), reviews.get(id), store) for id in ids]
        self._add_ranges(products, store, parts)
        if set(LINKS) & set(parts):
            self._add_linked(products, {part: more for part, more in parts.items() if part in LINKS}, store)
        if "gallery" in parts:
            galleries = self.magento.images.galleries(ids, store)
            for product in products:
                product["gallery"] = [{**one, "label": product["name"] if one["label"] is None else one["label"]} for one in galleries[product["id"]]]
        if "reviews" in parts:
            texts = self.magento.reviews.of_products(ids, store)
            for product in products:
                product["reviews"] = texts[product["id"]]
        if "categories" in parts:
            own = self.magento.categories.of_products(ids, store)
            loaded = self.magento.categories.load(unique(id for some in own.values() for id in some), store)
            for product in products:
                product["categories"] = [loaded[id] for id in own[product["id"]] if id in loaded]
        return products

    def _product(self, row, values, price, in_stock, tiers, review, store):
        price = {"regular": float(price["price"] or 0), "final": float(price["final_price"] or 0),
                 "lowest": float(price["min_price"] or 0), "highest": float(price["max_price"] or 0)}
        return {
            "id": row["entity_id"], "sku": row["sku"], "type": row["type_id"], "in_stock": in_stock, "price": price, "tiers": tiers,
            "rating": review["rating"] if review else 0, "review_count": review["count"] if review else 0,
            **values, "name": plain(values.get("name")),
        }

    def _add_ranges(self, products, store, parts):
        """price["min"] and price["max"]: the cheapest and the dearest thing one can buy, {regular, final}"""
        def of(type):
            return [one for one in products if one["type"] == type]
        configurable, grouped = of("configurable"), of("grouped")
        offers = self.magento.variants.offers([one["id"] for one in configurable], store)
        groups = self.magento.variants.groups([one["id"] for one in grouped], store)
        in_groups = unique(id for some in groups.values() for id in some)
        costs = self.magento.prices.index(in_groups, store)
        ids = [one["id"] for one in products] + [offer["id"] for some in offers.values() for offer in some] + in_groups
        today = self.magento.prices.without_old_rules(ids, store)
        for one in [offer for some in offers.values() for offer in some] + list(costs.values()):
            one["final_price"] = today.get(one.get("id") or one["entity_id"], one["final_price"])

        for product in products:
            price = product["price"]
            price["final"] = today.get(product["id"], price["final"])
            own = {"regular": price["regular"], "final": price["final"]}
            low, high = own, own
            if product["type"] == "configurable":
                some = [one for one in offers[product["id"]] if one["in_stock"]]
                if some:
                    low, high = ({"regular": float(one["price"]), "final": float(one["final_price"])} for one in (
                        min(some, key=lambda one: one["final_price"]), max(some, key=lambda one: one["final_price"])))
                else:
                    low, high = ({"regular": price[side], "final": price[side]} for side in ("lowest", "highest"))
            elif product["type"] == "grouped":
                some = [costs[id] for id in groups[product["id"]] if id in costs]
                if some:
                    low = high = {"regular": float(min(one["price"] for one in some)), "final": float(min(one["final_price"] for one in some))}
            elif product["type"] == "bundle":
                low, high = ({"regular": price[side], "final": price[side]} for side in ("lowest", "highest"))
            price["min"], price["max"] = low, high

        if "variants" in parts and configurable:
            self.magento.variants.add(configurable, offers, store, parts["variants"])
        if "items" in parts and grouped:
            items = {one["id"]: one for one in self.load(in_groups, store, parts["items"], visibilities=None)}
            for product in grouped:
                product["items"] = [items[id] for id in groups[product["id"]] if id in items]

    def _add_linked(self, products, parts, store):
        """related, upsell and crosssell together, with everything that any of them needs"""
        rows = self.db.select(
            """SELECT l.product_id, l.linked_product_id AS id, l.link_type_id AS type FROM catalog_product_link l
               LEFT JOIN catalog_product_link_attribute a ON a.link_type_id = l.link_type_id AND a.product_link_attribute_code = 'position'
               LEFT JOIN catalog_product_link_attribute_int p ON p.link_id = l.link_id AND p.product_link_attribute_id = a.product_link_attribute_id
               WHERE l.product_id IN :ids AND l.link_type_id IN :types ORDER BY p.value, l.link_id""",
            ids=[one["id"] for one in products], types=[LINKS[part] for part in parts])
        more = {}
        for wanted in parts.values():
            more = merge(more, wanted)
        linked = {one["id"]: one for one in self.load([row["id"] for row in rows], store, more) if one["in_stock"]}
        for product in products:
            for part in parts:
                product[part] = [linked[row["id"]] for row in rows
                                 if (row["product_id"], row["type"]) == (product["id"], LINKS[part]) and row["id"] in linked]


def merge(one, other):
    return {part: merge(one.get(part) or {}, other.get(part) or {}) for part in {**one, **other}}
