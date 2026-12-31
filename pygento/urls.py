from urllib.parse import unquote_plus, urlsplit

from pygento.errors import NotAnswered
from pygento.feature import Feature, unique

REDIRECTS = (301, 302)


class Urls(Feature):
    """The addresses of the shop (url_rewrite)."""

    def find(self, url, store):
        """{path, code, type, id}: where an address leads. `code` is 301 or 302 when the visitor must go to `path`,
        otherwise 0. None: there is no such address."""
        parts = urlsplit(url)
        if parts.scheme or parts.netloc:
            raise NotAnswered("absolute URL")
        path = parts.path.lstrip("/") or str(self.config("web/default/cms_home_page", store, "home")).split("|")[0]
        first = row = self._row(path, store) or self._by_target(path, store)
        if not row:
            return None
        code = 0
        for _ in range(20):
            if row["redirect_type"] not in REDIRECTS:
                break
            code = code or row["redirect_type"]
            following = self._row(row["target_path"], store)
            if not following:
                break
            row = following
        else:
            raise NotAnswered("redirects without an end")
        if not code and first["request_path"].rstrip("/") == path.rstrip("/") and first["request_path"] != path:
            code = 301  # only the last slash differs
        to = row["target_path"] if row["redirect_type"] in REDIRECTS else row["request_path"]
        if not row["entity_id"]:
            row = self._by_target(row["target_path"], store) or row
        return {"path": f"{to}?{parts.query}" if parts.query else to, "code": code,
                "type": row["entity_type"] if row["entity_id"] else None, "id": row["entity_id"]}

    def of(self, type, ids, store):
        """id => the address of a product, category or CMS page ("product", "category", "cms-page")"""
        rows = self.db.select(
            """SELECT entity_id, request_path FROM url_rewrite WHERE entity_type = :type AND entity_id IN :ids AND store_id = :store
               AND redirect_type = 0 AND metadata IS NULL ORDER BY url_rewrite_id DESC""", type=type, ids=ids, store=store["store_id"]) if ids else []
        return {row["entity_id"]: row["request_path"] for row in rows}

    def of_products_in_catalog(self, store, limit):
        """The addresses of the products a shopper finds in the catalog, the oldest first"""
        rows = self.db.select(
            f"""SELECT u.request_path FROM url_rewrite u WHERE u.entity_type = 'product' AND u.store_id = :store AND u.redirect_type = 0
                AND u.metadata IS NULL AND EXISTS (SELECT 1 FROM {self.magento.categories.index_table(store)} i
                    WHERE i.product_id = u.entity_id AND i.store_id = :store AND i.visibility IN (2, 4))
                ORDER BY u.entity_id LIMIT :limit""", store=store["store_id"], limit=limit)
        return [row["request_path"] for row in rows]

    def _row(self, path, store):
        paths = unique(one.rstrip("/") + end for one in (path, unquote_plus(path)) for end in ("", "/"))
        rows = self.db.select("SELECT * FROM url_rewrite WHERE request_path IN :paths AND store_id = :store ORDER BY url_rewrite_id",
                              paths=paths, store=store["store_id"])
        return min(rows, key=lambda row: row["request_path"] != path, default=None)

    def _by_target(self, path, store):
        return self.db.one("SELECT * FROM url_rewrite WHERE target_path = :path AND store_id = :store ORDER BY url_rewrite_id LIMIT 1",
                           path=path, store=store["store_id"])
