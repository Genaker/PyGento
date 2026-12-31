from pygento.attributes import CATEGORY
from pygento.errors import NotAnswered
from pygento.feature import Feature, plain, unique

CODES = ("name", "is_active", "include_in_menu", "url_key", "url_path", "display_mode", "is_anchor", "page_layout", "image",
         "landing_page", "meta_title", "meta_description")


class Categories(Feature):
    def load(self, ids, store, depth=0, more=()):
        """id => the category, with `children` for as many levels as `depth` says and with `parents` from the top.
        For each level two queries, however many categories there are. `more`: other values to read, ("description",)"""
        self._check(store)
        nodes, level, above = {}, unique(ids), {}
        for step in range(depth + 1):
            rows = self._rows(level) if step == 0 else rows
            own = [row["entity_id"] for row in rows]
            # the categories above the first level come with the same query
            parents = [] if step else [id for id in unique(int(id) for row in rows for id in row["path"].split("/")[2:-1]) if id not in own]
            values = self.magento.attributes.values(own + parents, (*CODES, *more), store["store_id"], CATEGORY)
            above.update({id: values[id] for id in parents})
            for row in rows:
                nodes[row["entity_id"]] = {**self._category(row, values[row["entity_id"]]), **{code: values[row["entity_id"]].get(code) for code in more}}
            if step:
                for row in rows:
                    if nodes[row["entity_id"]]["is_active"]:
                        nodes[row["parent_id"]]["children"].append(nodes[row["entity_id"]])
            if step == depth or not rows:
                break
            level = [row["entity_id"] for row in rows]
            for id in level:
                nodes[id]["children"] = []
            rows = self._rows(level, "parent_id")
        self._add_parents(nodes, above)
        return nodes

    def is_in(self, category, store):
        return category["path"][:2] == [1, store["root_category_id"]] or category["id"] == store["root_category_id"]

    def _check(self, store):
        if self.is_on("catalog/magento_catalogpermissions/enabled", store) or self.is_on("btob/website_configuration/sharedcatalog_active", store):
            raise NotAnswered("catalog permissions")

    def _rows(self, ids, column="entity_id"):
        return self.db.select(
            f"SELECT entity_id, parent_id, path, level, position FROM catalog_category_entity WHERE {column} IN :ids ORDER BY position, entity_id",
            ids=ids) if ids else []

    def _category(self, row, values):
        return {
            "id": row["entity_id"], "path": [int(id) for id in row["path"].split("/")], "level": row["level"], "position": row["position"],
            "name": plain(values.get("name")), "is_active": values.get("is_active") == "1", "in_menu": values.get("include_in_menu", "1") == "1",
            "is_anchor": int(values["is_anchor"]) if values.get("is_anchor") else None, "children": None,
            **{code: values.get(code) for code in ("url_key", "url_path", "display_mode", "page_layout", "image", "landing_page",
                                                    "meta_title", "meta_description")},
        }

    def _add_parents(self, nodes, values):
        known = {**{id: {"id": id, "name": plain(one.get("name")), "url_key": one.get("url_key"), "url_path": one.get("url_path"),
                         "is_active": one.get("is_active") == "1"} for id, one in values.items()}, **nodes}
        for node in nodes.values():
            node["parents"] = [{**{key: known[id][key] for key in ("id", "name", "url_key", "url_path")}, "level": level}
                               for level, id in enumerate(node["path"]) if 2 <= level < len(node["path"]) - 1 and known[id]["is_active"]]

    def product_counts(self, ids, store):
        """id => how many products a visitor sees in it"""
        stock = "" if self.magento.stock.shows_sold_out(store) else (
            " JOIN cataloginventory_stock_status s ON s.product_id = i.product_id AND s.stock_status = 1")
        rows = self.db.select(
            f"""SELECT i.category_id, COUNT(DISTINCT i.product_id) AS total FROM {self.index_table(store)} i{stock}
                WHERE i.category_id IN :ids AND i.store_id = :store AND i.visibility IN (2, 4) GROUP BY i.category_id""",
            ids=ids, store=store["store_id"]) if ids else []
        return {**dict.fromkeys(ids, 0), **{row["category_id"]: row["total"] for row in rows}}

    def of_products(self, ids, store):
        """product id => the ids of its categories"""
        found = {id: [] for id in ids}
        for row in self.db.select(
            f"""SELECT DISTINCT product_id, category_id FROM {self.index_table(store)} WHERE product_id IN :ids AND store_id = :store
                AND category_id NOT IN (SELECT root_category_id FROM store_group) ORDER BY product_id, category_id""",
                ids=ids, store=store["store_id"]) if ids else []:
            found[row["product_id"]].append(row["category_id"])
        return found

    def index_table(self, store):
        own = f"catalog_category_product_index_store{int(store['store_id'])}"
        return own if self.db.has_table(own) else "catalog_category_product_index"
