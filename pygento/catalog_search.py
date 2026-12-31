import json
import os
import re

import urllib3

from pygento.errors import NotAnswered, SearchTextNotAnswered
from pygento.feature import Feature

IN_CATALOG = [2, 4]
IN_SEARCH = [3, 4]
# The words that Magento takes out of an English search (stopwords_en_US.csv)
STOP_WORDS = set(["a", "an", "and", "are", "as", "at", "be", "but", "by", "for", "if", "in", "into", "is", "it", "no", "not", "of", "on", "or", "s", "such", "t", "that", "the", "their", "then", "there", "these", "they", "this", "to", "was", "will", "with"])
STEPS = (1, 10, 100, 1000, 10000, 100000)


class SearchServer(Feature):
    """Elasticsearch or OpenSearch of the shop: the address is OPENSEARCH_URL, or what the admin of Magento has."""

    def __init__(self, magento):
        super().__init__(magento)
        self.http = urllib3.PoolManager(maxsize=20, retries=urllib3.Retry(1, redirect=0), timeout=urllib3.Timeout(connect=2, read=5))

    def ask(self, store, body):
        url, headers = self._address(store)
        try:
            answer = self.http.request("POST", url, body=json.dumps(body), headers=headers)
        except urllib3.exceptions.HTTPError as problem:
            raise NotAnswered(f"search engine: {type(problem).__name__}") from problem
        if answer.status != 200:
            raise NotAnswered(f"search engine answered {answer.status}")
        return json.loads(answer.data)

    def _address(self, store):
        engine = self.config("catalog/search/engine", store)
        if not engine:
            raise NotAnswered("search engine setting")

        def setting(name, default):
            return self.config(f"catalog/search/{engine}_{name}", store, default)
        address = os.getenv("OPENSEARCH_URL")
        if not address:
            if setting("enable_auth", "0") == "1":
                raise NotAnswered("password of the search engine, set OPENSEARCH_URL")
            host = setting("server_hostname", "localhost")
            address = f"{host if '://' in host else 'http://' + host}:{setting('server_port', '9200')}"
        parts = urllib3.util.parse_url(address)
        headers = {"content-type": "application/json", **(urllib3.make_headers(basic_auth=parts.auth) if parts.auth else {})}
        base = f"{parts.scheme}://{parts.netloc}{(parts.path or '').rstrip('/')}"
        return f"{base}/{setting('index_prefix', 'magento2')}_product_{store['store_id']}/_search", headers


class CatalogSearch(Feature):
    """Which products are in a category or are found by a text, in which order, and their filters: from Magento's own
    search index, with the queries that Magento sends."""

    def find(self, store, categories=(), text=None, skus=(), filters=None, sort=None, page=1, size=12, with_filters=False, category_filter=True):
        """{ids, total, visibilities, filters}

        filters: {"color": ["49", "50"], "price": (10, 50)}, option ids and prices; None is no limit
        sort: position, name, price or relevance; "-price" is from the largest
        with_filters: count the products of every option too, [{code, label, position, options: [{value, label, count}]}]
        category_filter: False leaves the categories out of the filters, and nothing is read for them
        """
        layers = self.layers(store)
        visibilities = IN_SEARCH if text else IN_CATALOG
        must = [{"terms": {"visibility": visibilities}}]
        if categories:
            must.append({"terms": {"category_ids": list(categories)}})
        if skus:
            must.append({"terms": {"sku.keyword": list(skus)}})
        price = f"price_{store['customer_group_id']}_{store['website_id']}"
        for code, wanted in (filters or {}).items():
            if code == "price":
                must.append({"range": {price: {sign: float(limit) for sign, limit in zip(("gte", "lte"), wanted) if limit is not None}}})
            elif code in layers and layers[code]["input"] != "price":
                must.append({"terms": {code: list(wanted)}})
            else:
                raise NotAnswered(f"filter {code}")
        query = {"must": must, **(self._text(text, store) if text else {})}
        answer = self.magento.search_server.ask(store, {
            "query": {"bool": query}, "from": (page - 1) * size, "size": size, "_source": False, "track_total_hits": True,
            "sort": self._sort(sort or ("relevance" if text else "position" if len(categories) == 1 else None), categories, price),
            **({"aggs": self._counts(layers, price)} if with_filters else {}),
        })
        total = answer["hits"]["total"]["value"]
        return {"ids": [int(hit["_id"]) for hit in answer["hits"]["hits"]], "total": total, "visibilities": visibilities,
                "filters": self._filters(layers, answer["aggregations"], store, category_filter) if with_filters and total else []}

    def layers(self, store):
        """code => the attribute, those with "Use in Layered Navigation" """
        if self.config("catalog/layered_navigation/price_range_calculation", store, "auto") != "auto":
            raise NotAnswered("price steps of the admin")
        return {code: one for code, one in self.magento.attributes.all().items()
                if one["is_filterable"] and (one["input"] in ("select", "multiselect", "boolean") or code == "price")}

    def _text(self, text, store):
        """The relevance of Magento: the weight of each attribute plus one"""
        words = " ".join(word for word in text.split(" ") if word not in STOP_WORDS).strip()
        engine = self.config("catalog/search/engine", store)
        if self.config("general/locale/code", store, "en_US") != "en_US" or self.config(f"catalog/search/{engine}_minimum_should_match", store):
            raise NotAnswered("search settings")
        # Magento looks for a number in prices and other fields as well
        if not words or len(text) > 128 or re.search(r'["\\]', text) or re.fullmatch(r"[+-]?(\d+\.?\d*|\.\d+)(e[+-]?\d+)?", words, re.I):
            raise SearchTextNotAnswered("search text")
        weights = {"sku": 1, "name": 1}
        should = [{"match": {"sku": {"query": words, "boost": 2}}}, {"match": {"_search": {"query": words, "boost": 2}}}]
        for code, one in self.magento.attributes.all().items():
            if not (one["is_searchable"] or one["is_filterable"] or one["is_visible_in_advanced_search"] or one["is_filterable_in_search"]):
                continue
            weights[code] = one["search_weight"]
            if one["input"] in ("price", "date", "datetime", "weight") or one["backend"] in ("decimal", "datetime"):
                continue
            field = f"{code}_value" if one["input"] in ("select", "multiselect", "boolean") else code
            should.append({"match": {field: {"query": words, "boost": one["search_weight"] + 1}}})
        should.append({"match": {"_search": {"query": words, "boost": 2}}})
        should += [{"match_phrase_prefix": {code: {"query": words, "boost": weights[code] + 1, "analyzer": analyzer}}}
                   for code, analyzer in (("name", "prefix_search"), ("sku", "sku_prefix_search"))]
        return {"should": should, "minimum_should_match": 1}

    def _sort(self, sort, categories, price):
        def by_id(order):
            return {"_script": {"type": "number", "script": {"source": "Long.parseLong(doc['_id'].value)", "lang": "painless"}, "order": order}}
        if not sort:
            return [by_id("desc")]
        name, order = sort.lstrip("-"), "desc" if sort.startswith("-") else "asc"
        if name == "relevance":
            return [{"_score": {"order": "desc"}}, by_id("desc")]
        if name == "position" and len(categories) == 1:
            # a category without products has no such field
            return [{f"position_category_{categories[0]}": {"order": order, "unmapped_type": "integer"}}, by_id("desc")]
        if name in ("name", "price"):
            return [{"name.sort_name" if name == "name" else price: {"order": order}}, by_id(order)]
        raise NotAnswered(f"sort by {name}")

    def _counts(self, layers, price):
        counts = {f"layer_{code}": {"terms": {"field": code, "size": 500}} for code in layers if code != "price"}
        counts["categories"] = {"terms": {"field": "category_ids", "size": 500}}
        if "price" in layers:
            counts["price_max"] = {"max": {"field": price}}
            counts.update({f"price_{step}": {"histogram": {"field": price, "interval": step, "min_doc_count": 1}} for step in STEPS})
        return counts

    def _filters(self, layers, found, store, category_filter):
        names = self.magento.attributes.labels(store["store_id"])
        buckets = {code: {str(one["key"]): one["doc_count"] for one in found[f"layer_{code}"]["buckets"]} for code in layers if code != "price"}
        options = self.magento.attributes.options(
            sorted(layers[code]["id"] for code, some in buckets.items() if some and layers[code]["input"] != "boolean"), store["store_id"])
        result = []
        if "price" in layers:
            steps = self._price_steps(found)
            result.append({"code": "price", "label": names.get(layers["price"]["id"]) or layers["price"]["label"],
                           "position": layers["price"]["position"], "options": steps})
        if category_filter:
            result.append({"code": "category_uid", "label": "Category", "position": None, "options": self._categories(found, store)})
        for code, counts in buckets.items():
            layer = layers[code]
            known = {"0": "No", "1": "Yes"} if layer["input"] == "boolean" else {
                str(id): one["label"] for id, one in options.items() if one["attribute_id"] == layer["id"]}
            known.update({value: value for value in counts if value not in known})
            result.append({"code": code, "label": names.get(layer["id"]) or layer["label"], "position": layer["position"], "options": [
                {"value": value, "label": label, "count": counts.get(value, 0)} for value, label in known.items()
                # 2: "Filterable (no results)"
                if counts.get(value) or (counts and layer["is_filterable"] == 2)]})
        return [one for one in result if one["options"]]

    def _categories(self, found, store):
        if self.config("catalog/layered_navigation/display_category", store, "1") != "1":
            return []
        counts = {one["key"]: one["doc_count"] for one in found["categories"]["buckets"]}
        categories = self.magento.categories.load(list(counts), store)
        return [{"value": id, "label": categories[id]["name"], "count": count, "parent": categories[id]["path"][-2], "is_active": categories[id]["is_active"]}
                for id, count in counts.items() if id in categories and id != store["root_category_id"] and self.magento.categories.is_in(categories[id], store)]

    def _price_steps(self, found):
        """Magento's "auto" steps: the largest power of ten that gives two of them, not below 10"""
        step = 10 ** (len(str(int(found["price_max"]["value"] or 0))) - 1)
        if step not in STEPS:
            raise NotAnswered("price steps")
        while step > 10 and len(found[f"price_{step}"]["buckets"]) < 2:
            step //= 10
        numbers = [(int(one["key"] // step), one["doc_count"]) for one in found[f"price_{step}"]["buckets"]]
        return [{"value": f"{number * step}_{(number + 1) * step}", "label": f"{number * step}-{(number + 1) * step}", "count": count}
                for number, count in numbers]

    def sorts(self, store):
        """What a list can be sorted by: [{value, label}]"""
        names = self.magento.attributes.labels(store["store_id"])
        return [{"value": "position", "label": "Position"}] + [
            {"value": code, "label": names.get(one["id"]) or one["label"]}
            for code, one in self.magento.attributes.all().items() if one["used_for_sort_by"]]
