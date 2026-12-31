"""What the shop learns from its own catalog and orders: products close in meaning and products bought together.

Meaning needs `pip install -r requirements-ai.txt`. The model is small, runs on the processor of the server
and nothing leaves it: no keys and no other service.
"""

import glob
import hashlib
import json
import os
import re
import tempfile
import threading
import time
import zlib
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
    marks: object  # of the text of each product: a product is given to the model again only when its text changes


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

    def everything(self, store, size=6):
        """id => similar products, for every product of the catalog"""
        ids = self.known(store).ids.tolist()
        return {id: some for at in range(0, len(ids), 500) for id, some in self.similar(ids[at : at + 500], store, size).items()}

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
        return self._saved(store, version) or self._save(store, self._read(store, version, before or self._saved(store)))

    def _read(self, store, version, before):
        """Only the products whose text is new are given to the model; the others keep their rows."""
        import numpy

        rows = self.db.select(
            f"SELECT product_id, MAX(visibility) AS visibility FROM {self.magento.categories.index_table(store)}"
            " WHERE store_id = :store GROUP BY product_id ORDER BY product_id",
            store=store["store_id"],
        )
        ids = [row["product_id"] for row in rows]
        texts = [text for at in range(0, len(ids), 1000) for text in self._texts(ids[at : at + 1000], store)]
        marks = [zlib.crc32(f"{self.model} {text}".encode()) for text in texts]
        kept = dict(zip(zip(before.ids.tolist(), before.marks.tolist(), strict=True), before.vectors, strict=True)) if before else {}
        vectors = [kept.get(key) for key in zip(ids, marks, strict=True)]
        new = [place for place, vector in enumerate(vectors) if vector is None]
        for at in range(0, len(new), 1000):
            places = new[at : at + 1000]
            for place, vector in zip(places, self.embed([texts[place] for place in places]), strict=True):
                vectors[place] = vector
        return Index(
            version,
            numpy.array(ids, dtype=numpy.int64),
            numpy.array([row["visibility"] for row in rows], dtype=numpy.int8),
            numpy.stack(vectors) if vectors else numpy.zeros((0, 1), dtype=numpy.float32),
            numpy.array(marks, dtype=numpy.int64),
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
        return hashlib.sha1(f"{self.model} {self.length} {row['products']} {row['changed']}".encode()).hexdigest()[:16]

    def _folder(self):
        folder = os.getenv("AI_CACHE") or os.path.join(tempfile.gettempdir(), "pygento-ai")
        os.makedirs(folder, exist_ok=True)
        return folder

    def _files(self, store):
        """The files of the store, the newest first"""
        return sorted(glob.glob(os.path.join(self._folder(), f"meaning-{store['store_id']}-*.npz")), key=os.path.getmtime, reverse=True)

    def _saved(self, store, version=None):
        """The index of this version, or without a version the last one that was saved"""
        import numpy

        path = os.path.join(self._folder(), f"meaning-{store['store_id']}-{version}.npz") if version else next(iter(self._files(store)), "")
        try:
            with numpy.load(path) as saved:
                name = os.path.basename(path)[:-4].split("-")[-1]
                return Index(name, saved["ids"], saved["visibility"], saved["vectors"], saved["marks"])
        except (OSError, ValueError, KeyError):
            return None

    def _save(self, store, index):
        """Every worker of the server reads the same file; it is put in place whole, and the older ones are removed."""
        import numpy

        path = os.path.join(self._folder(), f"meaning-{store['store_id']}-{index.version}.npz")
        with tempfile.NamedTemporaryFile(dir=self._folder(), suffix=".tmp", delete=False) as file:
            numpy.savez(file, ids=index.ids, visibility=index.visibility, vectors=index.vectors, marks=index.marks)
        os.replace(file.name, path)
        for old in self._files(store)[1:]:
            os.remove(old)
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


class Indexer:
    """`python -m pygento.ai` learns every store view; with a folder it also writes what is learned as JSON,
    for a shop that is not PyGento: Magento itself, Laragento, anything that reads a file."""

    def __init__(self, magento):
        self.magento = magento

    def run(self, folder=None):
        for store in self.magento.stores.all():
            began = time.perf_counter()
            found = {"similar": self.magento.meaning.everything(store), "bought-together": self.magento.bought_together.known(store)}
            for name, products in found.items():
                if folder:
                    self._write(os.path.join(folder, f"{store['code']}-{name}.json"), products)
                yield f"{store['code']}: {name} of {len(products)} products"
            yield f"{store['code']}: {time.perf_counter() - began:.1f} s"

    def _write(self, path, products):
        """{"14": [12, 13, 8]}: the id of a product and the ids to show with it, the best first"""
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        with open(f"{path}.tmp", "w") as file:
            json.dump(products, file, separators=(",", ":"))
        os.replace(f"{path}.tmp", path)


if __name__ == "__main__":
    import sys

    from pygento import Magento

    for line in Indexer(Magento.connect()).run(*sys.argv[1:2]):
        print(line)
