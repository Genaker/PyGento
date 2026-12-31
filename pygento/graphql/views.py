"""Data of the library => the fields of Magento's GraphQL. A function is run only when its field is asked for."""
import base64
import binascii

from pygento.errors import NotAnswered
from pygento.graphql.query import LINKS
from pygento.graphql.schema import TYPES
from pygento.images import ROLES
from pygento.prices import money

SWATCHES = {0: "TextSwatchData", 1: "ColorSwatchData"}
NO_ROUTE = {"relative_url": None, "redirect_code": 0, "type": None}


def uid(value):
    return base64.b64encode(str(value).encode()).decode()


def id_of(value):
    try:
        return int(base64.b64decode(value, validate=True))
    except (binascii.Error, ValueError):
        raise NotAnswered("uid") from None


class Views:
    def __init__(self, magento, store):
        self.magento = magento
        self.store = store
        self.currency = magento.stores.currency(store)
        self.product_suffix = magento.stores.config("catalog/seo/product_url_suffix", store, ".html") or ""
        self.category_suffix = magento.stores.config("catalog/seo/category_url_suffix", store, ".html") or ""

    def money(self, value):
        return {"value": value, "currency": self.currency}

    def discount(self, regular, final, percent=None):
        off = money(regular - final) if regular > final else 0
        return {"amount_off": off, "percent_off": percent or (money(off / regular * 100) if off else 0)}

    def price(self, price):
        return {"regular_price": self.money(price["regular"]), "final_price": self.money(price["final"]),
                "discount": self.discount(price["regular"], price["final"])}

    def image(self, file, label, **more):
        return {"__typename": "ProductImage", "url": lambda info: self.magento.images.cached(file, self.store), "label": label, **more}

    def products(self, products):
        return [self.product(one) for one in products]

    def product(self, one):
        view = {
            "__typename": TYPES[one["type"]][0], **NO_ROUTE, "uid": uid(one["id"]), "id": one["id"], "sku": one["sku"], "name": one["name"],
            "url_key": one.get("url_key"), "url_suffix": self.product_suffix, "stock_status": "IN_STOCK" if one["in_stock"] else "OUT_OF_STOCK",
            "rating_summary": one["rating"], "review_count": one["review_count"], "staged": False,
            "small_image": self.image(one.get("small_image"), one.get("small_image_label") or one["name"]),
            "price_range": {"minimum_price": self.price(one["price"]["min"]), "maximum_price": self.price(one["price"]["max"])},
            "price_tiers": [{"quantity": tier["quantity"], "final_price": self.money(tier["price"]),
                             "discount": self.discount(one["price"]["regular"], tier["price"], tier["percent"])} for tier in one["tiers"]],
            **{code: one.get(code) for code in ("page_layout", "meta_title", "meta_description", "meta_keyword")},
            "short_description": lambda info: self.text(one, "short_description"), "description": lambda info: self.text(one, "description"),
        }
        if "gallery" in one:
            view["media_gallery"] = [self.picture(picture, one) for picture in one["gallery"]]
        if "reviews" in one:
            view["reviews"] = lambda info, pageSize, currentPage: self.reviews(one["reviews"], pageSize, currentPage)
        if "categories" in one:
            view["categories"] = self.categories(one["categories"])
        if "variants" in one:
            view["variants"] = [{"product": self.product(variant["product"]), "attributes": [
                {"uid": uid(f"configurable/{choice['attribute_id']}/{choice['value']}"), "code": choice["code"],
                 "value_index": choice["value"], "label": choice["label"]} for choice in variant["choice"]]} for variant in one["variants"]]
            view["configurable_options"] = [self.option(one, option) for option in one["options"]]
        if "items" in one:
            view["items"] = [{"product": self.product(item)} for item in one["items"]]
        for field, part in LINKS.items():
            if part in one:
                view[field] = self.products(one[part])
        return view

    def text(self, one, code):
        value = one.get(code) or ""
        if "{{" in value:
            raise NotAnswered(f"directives in the {code} of {one['sku']}")
        return {"html": value}

    def picture(self, picture, one):
        if picture["type"] != "image":
            raise NotAnswered("product video")
        return self.image(picture["file"], picture["label"], position=picture["position"], disabled=picture["disabled"],
                          types=[role for role in ROLES if one.get(role) == picture["file"]])

    def option(self, one, option):
        return {
            "uid": uid(f"configurable/{one['id']}/{option['attribute_id']}"), "attribute_uid": uid(option["attribute_id"]),
            "attribute_id": option["attribute_id"], "attribute_code": option["code"], "position": option["position"], "label": option["label"],
            "values": [{"uid": uid(f"configurable/{option['attribute_id']}/{value['id']}"), "label": value["label"], "value_index": value["id"],
                        "use_default_value": True, "swatch_data": self.swatch(value)} for value in option["values"]],
        }

    def swatch(self, value):
        if value["swatch_type"] is None:
            return None
        if value["swatch_type"] not in SWATCHES:
            raise NotAnswered("picture swatch")
        return {"__typename": SWATCHES[value["swatch_type"]], "value": value["swatch"]}

    def page_info(self, page, size, total):
        return {"current_page": page, "page_size": size, "total_pages": -(-total // size)}

    def reviews(self, reviews, size, page):
        if size < 1 or page < 1:
            raise NotAnswered("page of reviews")
        return {"page_info": self.page_info(page, size, len(reviews)), "items": [
            {"nickname": one["nickname"], "summary": one["title"], "text": one["text"], "created_at": one["created_at"], "average_rating": one["rating"]}
            for one in reviews[(page - 1) * size:page * size]]}

    def filters(self, filters, categories, only_children):
        view = []
        for one in filters:
            options = one["options"]
            if one["code"] == "category_uid":
                if only_children and categories:
                    options = [option for option in options if option["parent"] in categories and option["is_active"]]
                options = [{**option, "value": uid(option["value"])} for option in options]
            if options:
                view.append({"attribute_code": one["code"], "label": one["label"], "position": one["position"], "count": len(options), "options": options})
        return view

    def categories(self, categories):
        """Categories with their children; how many products are in them is one query for all."""
        ids, counts = [], {}

        def count(id):
            if not counts:
                counts.update(self.magento.categories.product_counts(ids, self.store))
            return counts[id]

        def children(one):
            if one["children"] is None:
                raise NotAnswered("children of the categories of a product")
            return one["children"]

        def image(one):
            if one["image"]:
                raise NotAnswered("category picture")

        def view(one):
            ids.append(one["id"])
            inside = None if one["children"] is None else [view(child) for child in one["children"]]
            return {
                "__typename": "CategoryTree", **NO_ROUTE, "uid": uid(one["id"]), "url_suffix": self.category_suffix,
                **{code: one[code] for code in ("id", "name", "level", "position", "is_anchor", "display_mode", "page_layout", "meta_title",
                                                 "meta_description", "url_path", "url_key")},
                "path": "/".join(map(str, one["path"])), "include_in_menu": int(one["in_menu"]),
                "image": lambda info: image(one),
                "breadcrumbs": [{"category_id": parent["id"], "category_uid": uid(parent["id"]), "category_level": parent["level"], "category_name": parent["name"],
                                 "category_url_path": parent["url_path"], "category_url_key": parent["url_key"]} for parent in one["parents"]] or None,
                "children": lambda info: children(one) and inside or [], "children_count": lambda info: str(len(children(one))),
                "product_count": lambda info: count(one["id"]), "products": {"total_count": lambda info: count(one["id"])},
            }
        return [view(one) for one in categories]

    def cms_page(self, page):
        return {"__typename": "CmsPage", **NO_ROUTE, "url_key": page["identifier"], **{code: page[code] for code in (
            "identifier", "title", "content_heading", "page_layout", "meta_title", "meta_description", "meta_keywords")}}

    def store_config(self, row):
        def setting(path, default):
            return self.magento.stores.config(path, row, default)
        return {
            "id": row["store_id"], "code": row["code"], "store_code": row["code"], "store_name": row["name"], "store_sort_order": row["sort_order"],
            "is_default_store": row["default_store_id"] == row["store_id"], "store_group_code": row["group_code"], "store_group_name": row["group_name"],
            "is_default_store_group": row["default_group_id"] == row["group_id"], "website_id": row["website_id"], "website_code": row["website_code"],
            "website_name": row["website_name"], "root_category_uid": uid(row["root_category_id"]), "locale": setting("general/locale/code", "en_US"),
            "base_currency_code": setting("currency/options/base", "USD"), "default_display_currency_code": setting("currency/options/default", "USD"),
            "welcome": setting("design/header/welcome", "Default welcome msg!"),
        }
