from pygento.feature import Feature


class Variants(Feature):
    """What is inside configurable and grouped products."""

    def offers(self, ids, store):
        """configurable id => [{id, price, final_price, in_stock}]: its variants that are switched on, from the price index"""
        found = {id: [] for id in ids}
        for row in self.db.select(
            """SELECT l.parent_id, l.product_id AS id, p.price, p.final_price, s.stock_status FROM catalog_product_super_link l
               JOIN catalog_product_index_price p ON p.entity_id = l.product_id AND p.website_id = :website AND p.customer_group_id = :group
               LEFT JOIN cataloginventory_stock_status s ON s.product_id = l.product_id
               WHERE l.parent_id IN :ids ORDER BY l.link_id""",
                ids=ids, website=store["website_id"], group=store["customer_group_id"]) if ids else []:
            found[row.pop("parent_id")].append({**row, "in_stock": row.pop("stock_status") == 1})
        return found

    def options(self, ids, store):
        """configurable id => [{attribute_id, code, label, position}], what the customer chooses"""
        found = {id: [] for id in ids}
        for row in self.db.select(
            """SELECT s.product_id, s.attribute_id, s.position, a.attribute_code AS code, a.frontend_label,
                      COALESCE(ls.value, ld.value) AS own_label, COALESCE(ls.use_default, ld.use_default) AS use_default
               FROM catalog_product_super_attribute s
               JOIN eav_attribute a ON a.attribute_id = s.attribute_id
               LEFT JOIN catalog_product_super_attribute_label ls ON ls.product_super_attribute_id = s.product_super_attribute_id AND ls.store_id = :store
               LEFT JOIN catalog_product_super_attribute_label ld ON ld.product_super_attribute_id = s.product_super_attribute_id AND ld.store_id = 0
               WHERE s.product_id IN :ids ORDER BY s.attribute_id""", ids=ids, store=store["store_id"]) if ids else []:
            label = self.magento.attributes.labels(store["store_id"]).get(row["attribute_id"]) or row["frontend_label"]
            found[row["product_id"]].append({
                "attribute_id": row["attribute_id"], "code": row["code"], "position": row["position"],
                "label": row["own_label"] if row["own_label"] and not row["use_default"] else label})
        return found

    def add(self, products, offers, store, parts):
        """Puts `options` and `variants` into configurable products (from Products.load())."""
        options = self.options([one["id"] for one in products], store)
        codes = sorted({option["code"] for some in options.values() for option in some})
        ids = [offer["id"] for one in products for offer in offers[one["id"]]]
        chosen = self.magento.attributes.values(ids, codes, store["store_id"])
        labels = self.magento.attributes.options(sorted({option["attribute_id"] for some in options.values() for option in some}), store["store_id"])
        inside = {one["id"]: one for one in self.magento.products.load(ids, store, parts, visibilities=None)}
        place = {id: number for number, id in enumerate(labels)}
        for product in products:
            product["variants"] = []
            for offer in offers[product["id"]]:
                values = chosen[offer["id"]]
                if offer["id"] in inside and all(option["code"] in values for option in options[product["id"]]):
                    product["variants"].append({"product": inside[offer["id"]], "choice": [
                        {"attribute_id": option["attribute_id"], "code": option["code"], "value": int(values[option["code"]]),
                         "label": labels[int(values[option["code"]])]["label"]} for option in options[product["id"]]]})
            for number, option in enumerate(options[product["id"]]):
                used = {variant["choice"][number]["value"] for variant in product["variants"]}
                option["values"] = [labels[id] for id in sorted(used, key=place.get)]
            product["options"] = options[product["id"]]

    def groups(self, ids, store):
        """grouped id => the ids of its parts that can be bought, in the order of the admin"""
        found = {id: [] for id in ids}
        for row in self.db.select(
            """SELECT l.product_id, l.linked_product_id AS id FROM catalog_product_link l
               JOIN cataloginventory_stock_status s ON s.product_id = l.linked_product_id AND s.stock_status = 1
               LEFT JOIN catalog_product_link_attribute a ON a.link_type_id = l.link_type_id AND a.product_link_attribute_code = 'position'
               LEFT JOIN catalog_product_link_attribute_int p ON p.link_id = l.link_id AND p.product_link_attribute_id = a.product_link_attribute_id
               WHERE l.product_id IN :ids AND l.link_type_id = 3 ORDER BY p.value, l.link_id""", ids=ids) if ids else []:
            found[row["product_id"]].append(row["id"])
        return found
