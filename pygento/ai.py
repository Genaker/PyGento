"""What the shop learns from its own catalog and orders: products close in meaning and products bought together.

Meaning needs `pip install -r requirements-ai.txt`. The model is small, runs on the processor of the server
and nothing leaves it: no keys and no other service.
"""

import hashlib
import os
import re
import tempfile
import threading
import time
from collections import defaultdict
from dataclasses import dataclass

from pygento.feature import Feature, plain

IN_CATALOG = (2, 4)
IN_SEARCH = (3, 4)
TAGS = re.compile(r"<[^>]+>|\s+")


class Learned(Feature):
    """Something that is learned from the whole store, kept in memory and learned again from time to time."""

    seconds = 600

    def __init__(self, magento):
        super().__init__(magento)
        self._known = {}  # store id => (until, what is learned)
        self._lock = threading.Lock()
        self._learning = set()

    def learn(self, store, before=None):
        raise NotImplementedError

    def known(self, store):
        """What is learned about the store; the first call waits until it is learned."""
        id = store["store_id"]
        found = self._known.get(id)
        if found and found[0] > time.monotonic():
            return found[1]
        with self._lock:
            found = self._known.get(id)
            if not found or found[0] <= time.monotonic():
                found = (time.monotonic() + self.seconds, self.learn(store, found and found[1]))
                self._known[id] = found
            return found[1]

    def ready(self, store):
        """For a page that must not wait: False while the store is learned for the first time, in the background."""
        id = store["store_id"]
        found = self._known.get(id)
        if (not found or found[0] <= time.monotonic()) and id not in self._learning:
            self._learning.add(id)
            threading.Thread(target=self._learn_aside, args=(store,), daemon=True).start()
        return found is not None

    def _learn_aside(self, store):
        try:
            self.known(store)
        finally:
            self._learning.discard(store["store_id"])


@dataclass
class Index:
    version: str
    ids: object  # the products, as numpy arrays of the same length
    visibility: object
    vectors: object


class Meaning(Learned):
    """Products by what their names and descriptions mean, not by their words."""

    model = "BAAI/bge-small-en-v1.5"
    question = "Represent this sentence for searching relevant passages: "
    length = 600
    least = 0.6  # how close a product must be to a text to answer it, 0..1

    def similar(self, ids, store, size=6):
        """id => the products closest in meaning, the closest first. One pass for all of them."""
        index = self.known(store)
        places = {int(id): place for place, id in enumerate(index.ids)}
        mine = [id for id in ids if id in places]
        found = {id: [] for id in ids}
        if mine:
            scores = index.vectors[[places[id] for id in mine]] @ index.vectors.T
            scores[:, ~self._seen(index, IN_CATALOG)] = -1
            for row, id in enumerate(mine):
                scores[row, places[id]] = -1
                found[id] = self._best(index, scores[row], size)
        return found

    def find(self, text, store, size=12):
        """The products that answer a text: "something warm for running in winter"."""
        index = self.known(store)
        if not text.strip() or not len(index.ids):
            return []
        scores = index.vectors @ self.embed([self.question + text])[0]
        scores[~self._seen(index, IN_SEARCH)] = -1
        return [id for id in self._best(index, scores, size) if scores[self._place(index, id)] >= self.least]

    def embed(self, texts):
        """A matrix with a row of length 1 for every text. Put a model of your own here."""
        import numpy
        from fastembed import TextEmbedding

        if not hasattr(self, "_model"):
            self._model = TextEmbedding(self.model, cache_dir=os.getenv("AI_MODELS") or None)
        return numpy.array(list(self._model.embed(texts, batch_size=64)), dtype=numpy.float32)

    def learn(self, store, before=None):
        version = self._version(store)
        if before and before.version == version:
            return before
        return self._saved(version) or self._save(self._read(store, version))

    def _read(self, store, version):
        import numpy

        rows = self.db.select(
            f"SELECT product_id, MAX(visibility) AS visibility FROM {self.magento.categories.index_table(store)}"
            " WHERE store_id = :store GROUP BY product_id ORDER BY product_id",
            store=store["store_id"],
        )
        ids = [row["product_id"] for row in rows]
        vectors = [self.embed(self._texts(ids[at : at + 1000], store)) for at in range(0, len(ids), 1000)]
        return Index(
            version,
            numpy.array(ids, dtype=numpy.int64),
            numpy.array([row["visibility"] for row in rows], dtype=numpy.int8),
            numpy.concatenate(vectors) if vectors else numpy.zeros((0, 1), dtype=numpy.float32),
        )

    def _texts(self, ids, store):
        values = self.magento.attributes.values(ids, ("name", "short_description", "description"), store["store_id"])
        return [
            TAGS.sub(" ", " ".join(plain(values[id].get(code)) or "" for code in ("name", "short_description", "description")))[
                : self.length
            ]
            for id in ids
        ]

    def _version(self, store):
        """Changes when a product is added, removed or saved"""
        row = self.db.one("SELECT COUNT(*) AS products, MAX(updated_at) AS changed FROM catalog_product_entity")
        return hashlib.sha1(f"{self.model} {self.length} {store['store_id']} {row['products']} {row['changed']}".encode()).hexdigest()[:16]

    def _file(self, version):
        folder = os.getenv("AI_CACHE") or os.path.join(tempfile.gettempdir(), "pygento-ai")
        os.makedirs(folder, exist_ok=True)
        return os.path.join(folder, f"meaning-{version}.npz")

    def _saved(self, version):
        import numpy

        try:
            with numpy.load(self._file(version)) as saved:
                return Index(version, saved["ids"], saved["visibility"], saved["vectors"])
        except (OSError, ValueError, KeyError):
            return None

    def _save(self, index):
        """Every worker of the server reads the same file; it is put in place whole."""
        import numpy

        path = self._file(index.version)
        with tempfile.NamedTemporaryFile(dir=os.path.dirname(path), suffix=".npz", delete=False) as file:
            numpy.savez(file, ids=index.ids, visibility=index.visibility, vectors=index.vectors)
        os.replace(file.name, path)
        return index

    def _seen(self, index, visibilities):
        import numpy

        return numpy.isin(index.visibility, visibilities)

    def _place(self, index, id):
        return int((index.ids == id).argmax())

    def _best(self, index, scores, size):
        return [int(index.ids[place]) for place in (-scores).argsort()[:size] if scores[place] > -1]


class BoughtTogether(Learned):
    """Products that were in the same orders, from Magento's own orders of the last `days`."""

    seconds = 3600
    days = 365
    kept = 12

    def of(self, ids, store, size=6):
        """id => the products ordered with it, the most frequent first"""
        known = self.known(store)
        return {id: known.get(id, [])[:size] for id in ids}

    def learn(self, store, before=None):
        since = time.strftime("%Y-%m-%d", time.gmtime(time.time() - self.days * 86400))
        rows = self.db.select(
            """SELECT one.product_id AS id, other.product_id AS other, COUNT(*) AS orders
               FROM sales_order_item one
               JOIN sales_order_item other ON other.order_id = one.order_id AND other.product_id <> one.product_id
               WHERE one.store_id = :store AND one.created_at >= :since AND one.parent_item_id IS NULL AND other.parent_item_id IS NULL
               GROUP BY one.product_id, other.product_id
               ORDER BY orders DESC, other.product_id""",
            store=store["store_id"],
            since=since,
        )
        found = defaultdict(list)
        for row in rows:
            if len(found[row["id"]]) < self.kept:
                found[row["id"]].append(row["other"])
        return dict(found)


if __name__ == "__main__":
    # the indexer: python -m pygento.ai, after products change or from cron; the shop then only reads what is ready
    from pygento import Magento

    shop = Magento.connect()
    for view in shop.stores.all():
        for feature in (shop.meaning, shop.bought_together):
            began = time.perf_counter()
            learned = feature.known(view)
            size = len(getattr(learned, "ids", learned))
            print(f"{view['code']}: {type(feature).__name__} {size} products, {time.perf_counter() - began:.1f} s")
