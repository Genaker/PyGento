from pygento.feature import Feature, unique


class Cms(Feature):
    """CMS pages and blocks. The content has Magento's own directives, {{widget ...}}, and is not rendered here."""

    def page(self, store, identifier=None, id=None):
        """An active page; the one of the store view before the one for all"""
        by = "p.page_id = :id" if id else "p.identifier = :identifier"
        return self.db.one(
            f"""SELECT p.* FROM cms_page p JOIN cms_page_store s ON s.page_id = p.page_id
                WHERE {by} AND p.is_active = 1 AND s.store_id IN (0, :store) ORDER BY s.store_id DESC LIMIT 1""",
            store=store["store_id"], **({"id": id} if id else {"identifier": identifier}))

    def blocks(self, identifiers, store):
        """identifier => the block"""
        if not identifiers:
            return {}
        rows = self.db.select(
            """SELECT b.block_id, b.identifier, b.title, b.content FROM cms_block b JOIN cms_block_store s ON s.block_id = b.block_id
               WHERE b.identifier IN :identifiers AND b.is_active = 1 AND s.store_id IN (0, :store) ORDER BY s.store_id""",
            identifiers=unique(identifiers), store=store["store_id"])
        return {row["identifier"]: row for row in rows}
