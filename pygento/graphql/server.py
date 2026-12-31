import logging
from functools import lru_cache

from graphql import GraphQLError, execute, parse, validate

from pygento.errors import NotAnswered
from pygento.graphql.query import category_depth, fields_of, product_parts
from pygento.graphql.schema import schema
from pygento.graphql.views import Views, id_of

logger = logging.getLogger(__name__)


@lru_cache(maxsize=500)
def _document(query):
    """A storefront sends the same few queries all the time: each text is parsed and checked once."""
    document = parse(query, max_tokens=5000)
    return document, validate(schema, document)


def list_of(condition, what):
    """{"eq": "1"} or {"in": ["1", "2"]}"""
    if not isinstance(condition, dict) or not condition or set(condition) - {"eq", "in"}:
        raise NotAnswered(what)
    values = ([condition["eq"]] if condition.get("eq") is not None else []) + list(condition.get("in") or [])
    if not values:
        raise NotAnswered(what)
    return [str(value) for value in values]


def number(value, what):
    try:
        return int(value)
    except (TypeError, ValueError):
        raise NotAnswered(what) from None


class GraphQL:
    """Answers a request: {"data": ...}, or {"errors": [...]} without data. So a gateway can send what is not answered here
    to Magento, and never gets half an answer."""

    def __init__(self, magento):
        self.magento = magento
        self.fields = {name: getattr(self, name) for name in schema.query_type.fields}

    def answer(self, params, store_code=None, authorization=None, currency=None):
        try:
            query = params.get("query") if isinstance(params, dict) else None
            if not query or not isinstance(query, str):
                raise NotAnswered("Query is missing")
            document, problems = _document(query)
            if problems:
                return self._errors(problems)
            store = self.magento.stores.get(store_code)
            if not store:
                raise NotAnswered("unknown store")
            store = self.magento.customers.store_for(store, authorization)
            views = Views(self.magento, store)
            if currency and currency != views.currency:
                raise NotAnswered("converted prices")
            result = execute(schema, document, root_value=self.fields, context_value=views,
                             variable_values=params.get("variables") or {}, operation_name=params.get("operationName"))
            return self._errors(result.errors) if result.errors else {"data": result.data}
        except (NotAnswered, GraphQLError) as problem:
            return self._errors([problem])
        except Exception as problem:
            return self._errors([GraphQLError("", original_error=problem)])

    def _errors(self, problems):
        errors = []
        for problem in problems:
            cause = getattr(problem, "original_error", None)
            if cause and not isinstance(cause, (NotAnswered, GraphQLError)):
                # what went wrong inside stays in the log
                logger.error("GraphQL", exc_info=cause)
                errors.append({"message": "Internal server error"})
            else:
                errors.append({"message": getattr(problem, "message", None) or str(problem), **({"path": problem.path} if getattr(problem, "path", None) else {})})
        return {"errors": errors}

    # ---- the fields of Query ----

    def products(self, info, pageSize, currentPage, search=None, filter=None, sort=None):
        store, views, fields = info.context.store, info.context, fields_of(info)
        if not (search or filter) or pageSize < 1 or currentPage < 1 or pageSize > 300:
            raise NotAnswered("product query")
        wanted = self._wanted(filter or {}, sort)
        parts = product_parts(fields.get("items", {}))
        # products by SKU need no search index
        if set(filter or {}) == {"sku"} and not search and not sort and "aggregations" not in fields:
            if len(wanted["skus"]) > pageSize or currentPage > 1:
                raise NotAnswered("more products than one page")
            items = self.magento.products.by_sku(wanted["skus"], store, parts)
            total, filters = len(items), []
        else:
            found = self.magento.search.find(store, text=search, page=currentPage, size=pageSize, with_filters="aggregations" in fields, **wanted)
            total, filters = found["total"], found["filters"]
            if total and (currentPage - 1) * pageSize >= total:
                raise NotAnswered("page past the last one")
            items = self.magento.products.load(found["ids"], store, parts, found["visibilities"]) if "items" in fields else []
            if "items" in fields and len(items) != len(found["ids"]):
                raise NotAnswered("the search index is behind the database")
        return {
            "items": views.products(items), "total_count": total, "page_info": views.page_info(currentPage, pageSize, total),
            "aggregations": lambda info, filter=None: views.filters(
                filters, wanted["categories"], ((filter or {}).get("category") or {}).get("includeDirectChildrenOnly")),
            "sort_fields": lambda info: {"default": self.magento.stores.config("catalog/frontend/default_sort_by", store, "position"),
                                         "options": self.magento.search.sorts(store)},
        }

    def _wanted(self, conditions, sort):
        """The arguments of CatalogSearch.find()"""
        wanted = {"categories": [], "skus": [], "filters": {}, "sort": None}
        for code, condition in conditions.items():
            if code == "category_uid":
                wanted["categories"] = [id_of(value) for value in list_of(condition, code)]
            elif code == "category_id":
                wanted["categories"] = [number(value, code) for value in list_of(condition, code)]
            elif code == "sku":
                wanted["skus"] = list_of(condition, code)
            elif code == "price":
                try:
                    wanted["filters"][code] = tuple(None if condition.get(side) is None else float(condition[side]) for side in ("from", "to"))
                except (AttributeError, ValueError):
                    raise NotAnswered("filter price") from None
            else:
                wanted["filters"][code] = list_of(condition, f"filter {code}")
        if sort:
            [(code, direction), *more] = sort.items()
            if more or direction not in ("ASC", "DESC"):
                raise NotAnswered("sort")
            wanted["sort"] = f"-{code}" if direction == "DESC" and code != "relevance" else code
        return wanted

    def _categories(self, info, filters, fields):
        """The active categories of the store, by their position"""
        store = info.context.store
        if not filters:
            ids = [store["root_category_id"]]
        elif len(filters) > 1:
            raise NotAnswered("category filter")
        elif "ids" in filters:
            ids = [number(value, "category filter") for value in list_of(filters["ids"], "category filter")]
        else:
            ids = [id_of(value) for value in list_of(filters["category_uid"], "category filter")]
        categories = self.magento.categories
        found = [one for one in (categories.load(ids, store, category_depth(fields)).get(id) for id in dict.fromkeys(ids))
                 if one and one["is_active"] and categories.is_in(one, store)]
        return sorted(found, key=lambda one: (one["position"], one["id"]))

    def categoryList(self, info, filters=None):
        return info.context.categories(self._categories(info, filters, fields_of(info)))

    def categories(self, info, pageSize, currentPage, filters=None):
        if pageSize < 1 or currentPage < 1:
            raise NotAnswered("page of categories")
        found = self._categories(info, filters, fields_of(info).get("items", {}))
        return {"items": info.context.categories(found[(currentPage - 1) * pageSize:currentPage * pageSize]), "total_count": len(found),
                "page_info": info.context.page_info(currentPage, pageSize, len(found))}

    def route(self, info, url):
        views, store = info.context, info.context.store
        if url.strip() in ("", "0"):
            raise NotAnswered("empty url")
        found = self.magento.urls.find(url, store)
        if not found:
            return None
        route = {"relative_url": found["path"], "redirect_code": found["code"], "type": found["type"] and found["type"].upper().replace("-", "_")}
        fields, view = fields_of(info), None
        if found["type"] == "product":
            product = self.magento.products.get(found["id"], store, product_parts(fields))
            view = product and views.product(product)
        elif found["type"] == "category":
            category = self.magento.categories.load([found["id"]], store, category_depth(fields)).get(found["id"])
            view = category and views.categories([category])[0]
        elif found["type"] == "cms-page":
            page = self.magento.cms.page(store, id=found["id"])
            view = page and views.cms_page(page)
        elif not found["type"]:
            view = {"__typename": "RoutableUrl"}
        if not view:
            raise NotAnswered(f"{found['type']} {found['id']}")
        return {**view, **route}

    def cmsPage(self, info, id=None, identifier=None):
        page = self.magento.cms.page(info.context.store, identifier, id) if id or identifier else None
        if not page:
            raise NotAnswered("CMS page")
        return info.context.cms_page(page)

    def cmsBlocks(self, info, identifiers=None):
        blocks = self.magento.cms.blocks(identifiers or [], info.context.store)
        if not blocks or set(identifiers) - set(blocks):
            raise NotAnswered("CMS block")
        return {"items": [blocks[identifier] for identifier in dict.fromkeys(identifiers)]}

    def storeConfig(self, info):
        return info.context.store_config(info.context.store)

    def availableStores(self, info, useCurrentGroup=False):
        store = info.context.store
        return [info.context.store_config(one) for one in self.magento.stores.all()
                if one["website_id"] == store["website_id"] and (not useCurrentGroup or one["group_id"] == store["group_id"])]

    def currency(self, info):
        store, stores = info.context.store, self.magento.stores
        base = info.context.currency
        codes = stores.config("currency/options/allow", store, "USD,EUR").split(",")
        rates = {**stores.rates(base), base: 1}
        if set(codes) - set(rates):
            raise NotAnswered("currency without a rate")
        return {
            "base_currency_code": base, "base_currency_symbol": stores.symbol(base, store), "default_display_currency_code": base,
            "default_display_currency_symbol": stores.symbol(base, store), "available_currency_codes": codes,
            "exchange_rates": [{"currency_to": code, "rate": rates[code]} for code in codes],
        }
