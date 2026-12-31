"""What a query asks for, to read exactly that and to read it once for all products."""
from graphql import FragmentSpreadNode, InlineFragmentNode

from pygento.errors import NotAnswered

MAX_DEPTH = 15
LINKS = {"related_products": "related", "upsell_products": "upsell", "crosssell_products": "crosssell"}
ATTRIBUTES = ("url_key", "page_layout", "short_description", "description", "meta_title", "meta_description", "meta_keyword")


def selected(nodes, fragments, depth=0):
    """The fields under these ones, those of fragments too: {"items": {"sku": {}, ...}}"""
    if depth > MAX_DEPTH:
        raise NotAnswered("a query as deep as this")
    found = {}

    def add(selections):
        for one in selections:
            if isinstance(one, FragmentSpreadNode):
                add(fragments[one.name.value].selection_set.selections)
            elif isinstance(one, InlineFragmentNode):
                add(one.selection_set.selections)
            else:
                found.setdefault(one.name.value, []).append(one)
    for node in nodes:
        if node.selection_set:
            add(node.selection_set.selections)
    return {name: selected(some, fragments, depth + 1) for name, some in found.items()}


def fields_of(info):
    return selected(info.field_nodes, info.fragments)


def product_parts(fields):
    """Fields of a product => `parts` of Products.load()"""
    attributes = [code for code in ATTRIBUTES if code in fields] + (["small_image", "small_image_label"] if "small_image" in fields else [])
    parts = {"attributes": dict.fromkeys(attributes, {})} if attributes else {}
    if "rating_summary" in fields or "review_count" in fields:
        parts["rating"] = {}
    if "price_tiers" in fields:
        parts["tiers"] = {}
    if "media_gallery" in fields:
        parts["gallery"] = {}
    if "variants" in fields or "configurable_options" in fields:
        parts["variants"] = product_parts(fields.get("variants", {}).get("product", {}))
    if "items" in fields:
        parts["items"] = product_parts(fields["items"].get("product", {}))
    for name in ("reviews", "categories"):
        if name in fields:
            parts[name] = {}
    for name, part in LINKS.items():
        if name in fields:
            parts[part] = product_parts(fields[name])
    return parts


def category_depth(fields):
    """How many levels of children are asked for"""
    if "children" in fields:
        return 1 + category_depth(fields["children"])
    return 1 if "children_count" in fields else 0
