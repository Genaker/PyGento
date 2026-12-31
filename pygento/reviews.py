from pygento.feature import Feature


class Reviews(Feature):
    def summary(self, ids, store):
        """id => {rating, count}; the rating is in percent"""
        if not ids:
            return {}
        return {int(row["entity_pk_value"]): {"rating": float(row["rating_summary"] or 0), "count": row["reviews_count"] or 0}
                for row in self.db.select(
                    """SELECT entity_pk_value, rating_summary, reviews_count FROM review_entity_summary
                       WHERE entity_type = 1 AND store_id = :store AND entity_pk_value IN :ids""", ids=ids, store=store["store_id"])}

    def of_products(self, ids, store):
        """id => its approved reviews, the newest first: [{nickname, title, text, created_at, rating}]"""
        found = {id: [] for id in ids}
        if not ids or self.config("catalog/review/active", store, "1") == "0":
            return found
        rows = self.db.select(
            f"""SELECT r.review_id, r.entity_pk_value AS product_id, d.title, d.detail, d.nickname,
                       CAST(r.created_at AS {self.db.text_type}) AS created_at,
                       (SELECT AVG(v.percent) FROM rating_option_vote v JOIN rating_store rs ON rs.rating_id = v.rating_id
                        AND rs.store_id = :store WHERE v.review_id = r.review_id) AS rating
                FROM review r JOIN review_detail d ON d.review_id = r.review_id
                JOIN review_store s ON s.review_id = r.review_id AND s.store_id = :store
                WHERE r.entity_id = 1 AND r.entity_pk_value IN :ids AND r.status_id = 1 ORDER BY r.created_at DESC, r.review_id""",
            ids=ids, store=store["store_id"])
        for row in rows:
            found[int(row["product_id"])].append({
                "nickname": row["nickname"], "title": row["title"], "text": row["detail"], "created_at": row["created_at"][:19],
                "rating": round(float(row["rating"] or 0), 2)})
        return found
