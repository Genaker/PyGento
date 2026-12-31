import html
import re

DIRECTIVE = re.compile(r"\{\{(\w+)(.*?)\}\}", re.S)
VALUE = re.compile(r"""(\w+)=(["'])(.*?)\2""", re.S)


class Content:
    """Texts of the admin, with Magento's directives in them: {{store url="about-us"}}, {{media url="..."}} and {{block id="..."}}.
    The others, such as widgets, are PHP classes of Magento and leave nothing."""

    def __init__(self, magento):
        self.magento = magento

    def render(self, text, store, depth=3):
        found = [
            (name, {key: html.unescape(value) for key, _, value in VALUE.findall(more)}) for name, more in DIRECTIVE.findall(text or "")
        ]
        names = [values.get("id") or values.get("block_id") for name, values in found if name == "block"]
        blocks = self.magento.cms.blocks([name for name in names if name], store) if depth and any(names) else {}
        values = iter(found)

        def replace(_):
            name, value = next(values)
            if name == "store":
                return html.escape("/" + (value.get("url") or value.get("direct_url") or "").lstrip("/"))
            if name == "media":
                return html.escape(self.magento.images.base_url(store) + value.get("url", ""))
            if name == "block":
                block = blocks.get(value.get("id") or value.get("block_id"))
                return self.render(block["content"], store, depth - 1) if block else ""
            return ""

        return DIRECTIVE.sub(replace, text or "")
