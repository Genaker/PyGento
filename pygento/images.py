import hashlib

from pygento.errors import NotAnswered
from pygento.feature import Feature, plain

ROLES = ("image", "small_image", "thumbnail")


class Images(Feature):
    def base_url(self, store):
        """The folder of the pictures, https before http"""
        for scheme in ("secure", "unsecure"):
            media = self.config(f"web/{scheme}/base_media_url", store)
            base = self.config(f"web/{scheme}/base_url", store)
            url = media or (f"{base}media/" if base else None)
            if url and "{{" not in url:
                return url
        raise NotAnswered("base URL of the shop")

    def cached(self, file, store):
        """The picture in Magento's image cache, where its GraphQL sends: the folder is a hash of the picture's settings."""
        if not file or file == "no_selection":
            raise NotAnswered("placeholder picture")
        if self.config("design/watermark/small_image_image", store):
            raise NotAnswered("watermark")
        quality = int(self.config("system/upload_configuration/jpeg_quality", store, "80"))
        settings = f"h:empty_w:empty_rgb255,255,255_r:empty_q:{quality}_proportional_frame_transparency_doconstrainonly"
        return f"{self.base_url(store)}catalog/product/cache/{hashlib.md5(settings.encode()).hexdigest()}{file}"

    def galleries(self, ids, store):
        """id => [{file, label, position, disabled, type}]; a label that was never set is None"""
        found = {id: [] for id in ids}
        if not ids:
            return found
        for row in self.db.select(
            """SELECT l.entity_id, g.value AS file, g.media_type AS type, COALESCE(s.label, d.label) AS label,
                      COALESCE(s.position, d.position) AS position, COALESCE(s.disabled, d.disabled) AS disabled
               FROM catalog_product_entity_media_gallery_value_to_entity l
               JOIN catalog_product_entity_media_gallery g ON g.value_id = l.value_id
               LEFT JOIN catalog_product_entity_media_gallery_value s ON s.value_id = g.value_id AND s.entity_id = l.entity_id AND s.store_id = :store
               LEFT JOIN catalog_product_entity_media_gallery_value d ON d.value_id = g.value_id AND d.entity_id = l.entity_id AND d.store_id = 0
               WHERE l.entity_id IN :ids AND g.disabled = 0 ORDER BY position, g.value_id""", ids=ids, store=store["store_id"]):
            row["disabled"] = bool(row["disabled"])
            row["label"] = plain(row["label"]) if row["label"] else row["label"]
            found[row.pop("entity_id")].append(row)
        return found
