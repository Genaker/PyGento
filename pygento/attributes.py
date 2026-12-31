from pygento.feature import Feature

PRODUCT = "catalog_product_entity"
CATEGORY = "catalog_category_entity"
TYPES = {CATEGORY: 3, PRODUCT: 4}
BACKENDS = ("varchar", "int", "decimal", "text", "datetime")


class Attributes(Feature):
    """Values of products and categories, which Magento keeps in five tables by their type."""

    def all(self, entity=PRODUCT):
        """code => the attribute"""
        def load():
            more = ", c.is_filterable, c.is_searchable, c.is_filterable_in_search, c.is_visible_in_advanced_search, c.search_weight, c.used_for_sort_by, c.position"
            return {row["code"]: row for row in self.db.select(
                f"""SELECT a.attribute_id AS id, a.attribute_code AS code, a.backend_type AS backend, a.frontend_input AS input,
                           a.frontend_label AS label{more}
                    FROM eav_attribute a LEFT JOIN catalog_eav_attribute c ON c.attribute_id = a.attribute_id
                    WHERE a.entity_type_id = :type ORDER BY a.attribute_id""", type=TYPES[entity])}
        return self.db.remember(("attributes", entity), load, 60)

    def values(self, ids, codes, store_id, entity=PRODUCT):
        """id => {code: value}, as text; the value of the store view before the default one. One query for all."""
        found = {id: {} for id in ids}
        known = self.all(entity)
        tables = {}
        for code in codes:
            if code in known and known[code]["backend"] in BACKENDS:
                tables.setdefault(known[code]["backend"], []).append(known[code])
        if not found or not tables:
            return found
        parts = [
            f"""SELECT entity_id, attribute_id, store_id, CAST(value AS {self.db.text_type}) AS value FROM {entity}_{backend}
                WHERE entity_id IN :ids AND attribute_id IN :{backend} AND store_id IN (0, :store)"""
            for backend in tables]
        rows = self.db.select(" UNION ALL ".join(parts), ids=ids, store=store_id,
                              **{backend: [one["id"] for one in some] for backend, some in tables.items()})
        names = {one["id"]: one["code"] for some in tables.values() for one in some}
        for row in sorted(rows, key=lambda row: row["store_id"]):
            found[row["entity_id"]][names[row["attribute_id"]]] = row["value"]
        return found

    def labels(self, store_id):
        """attribute id => its name in the store view, where it has one of its own"""
        return self.db.remember(("labels", store_id), lambda: {
            row["attribute_id"]: row["value"] for row in self.db.select(
                "SELECT attribute_id, value FROM eav_attribute_label WHERE store_id = :store", store=store_id) if row["value"]}, 60)

    def options(self, attribute_ids, store_id):
        """option id => {id, attribute_id, label, sort_order, swatch_type, swatch}, in the order of the admin"""
        if not attribute_ids:
            return {}
        rows = self.db.select(
            """SELECT o.option_id AS id, o.attribute_id, o.sort_order, COALESCE(vs.value, vd.value) AS label,
                      COALESCE(ss.type, sd.type) AS swatch_type, COALESCE(ss.value, sd.value) AS swatch
               FROM eav_attribute_option o
               LEFT JOIN eav_attribute_option_value vs ON vs.option_id = o.option_id AND vs.store_id = :store
               LEFT JOIN eav_attribute_option_value vd ON vd.option_id = o.option_id AND vd.store_id = 0
               LEFT JOIN eav_attribute_option_swatch ss ON ss.option_id = o.option_id AND ss.store_id = :store
               LEFT JOIN eav_attribute_option_swatch sd ON sd.option_id = o.option_id AND sd.store_id = 0
               WHERE o.attribute_id IN :ids ORDER BY o.sort_order, o.option_id""", ids=attribute_ids, store=store_id)
        return {row["id"]: row for row in rows}
