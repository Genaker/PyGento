"""What Magento itself has to do, through its own GraphQL: carts, orders and logins. Its rules, taxes and modules stay in force."""

import json
import logging

import urllib3

log = logging.getLogger(__name__)
FOR_VISITORS = {"graphql-input", "graphql-no-such-entity", "graphql-authorization", "graphql-authentication", "graphql-already-exists"}


class Refused(Exception):
    """Magento said no, and why, in words for the visitor."""

    def __init__(self, message, category="graphql-input"):
        super().__init__(message)
        self.category = category

    @property
    def is_missing(self):
        return self.category == "graphql-no-such-entity"

    @property
    def is_gone(self):
        """The cart is ordered, or is not this visitor's any more"""
        return self.is_missing or self.is_login

    @property
    def is_login(self):
        return self.category in ("graphql-authorization", "graphql-authentication")


class MagentoDown(Exception):
    """No answer. A change may have been made or not."""


class MagentoApi:
    def __init__(self, url):
        self.url = f"{url}/graphql"
        # never sent twice: the second one could be a second order
        self.http = urllib3.PoolManager(maxsize=40, retries=False, timeout=urllib3.Timeout(connect=3, read=60))

    def ask(self, query, store, token=None, **variables):
        headers = {"Content-Type": "application/json", "Store": store["code"], **({"Authorization": f"Bearer {token}"} if token else {})}
        try:
            answer = self.http.request("POST", self.url, body=json.dumps({"query": query, "variables": variables}), headers=headers)
            result = json.loads(answer.data)
        except (urllib3.exceptions.HTTPError, ValueError) as problem:
            raise MagentoDown(type(problem).__name__) from problem
        if not isinstance(result, dict) or not (result.get("errors") or result.get("data")):
            raise MagentoDown(f"HTTP {answer.status}")
        if result.get("errors"):
            error = result["errors"][0]
            category = (error.get("extensions") or {}).get("category")
            if category not in FOR_VISITORS:
                log.error("Magento: %s", error.get("message"))
                raise MagentoDown("an error inside Magento")
            raise Refused(error["message"], category)
        return result["data"]
