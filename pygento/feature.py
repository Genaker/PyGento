import base64
import html


class Feature:
    """One feature of Magento: its tables and its rules. The others are reached through self.magento.

    A method that reads a table takes a list of ids and is one query, however long the list is.
    """

    def __init__(self, magento):
        self.magento = magento
        self.db = magento.db

    def config(self, path, store, default=None):
        return self.magento.stores.config(path, store, default)

    def is_on(self, path, store, default="0"):
        return str(self.config(path, store, default)) == "1"


def plain(value):
    """Names are saved with HTML entities: "Band&trade;" is "Band™"."""
    return html.unescape(value) if value else None


def uid(value):
    """Magento's public ids"""
    return base64.b64encode(str(value).encode()).decode()


def unique(values):
    return list(dict.fromkeys(values))
