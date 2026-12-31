import base64
import hashlib
import hmac
import json
import time

from pygento.errors import NotAnswered
from pygento.feature import Feature

CUSTOMER = 3
HASHES = {"HS256": hashlib.sha256, "HS384": hashlib.sha384, "HS512": hashlib.sha512}


def encode(data):
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def decode(part):
    try:
        found = json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))
        return found if isinstance(found, dict) else {}
    except ValueError:
        return {}


class Customers(Feature):
    """Customers with a token of Magento (generateCustomerToken): they get the prices of their customer group.

    Magento signs a token with the key of the shop, `crypt/key` of app/etc/env.php. Whoever has the key can log in as anybody.
    """

    def store_for(self, store, authorization):
        """The store as this visitor sees it. A token that is wrong, old or revoked is an error, not a guest."""
        if not authorization:
            return store
        kind, _, token = authorization.partition(" ")
        customer = self.of_token(token.strip(), store) if kind.lower() == "bearer" else None
        if not customer:
            raise NotAnswered("customer token")
        return {**store, "customer_group_id": customer["group_id"]}

    def of_token(self, token, store):
        parts = token.split(".")
        if len(parts) != 3 or not self.magento.crypt_key:
            return None
        # the algorithm is the shop's, not the one that the token names
        algorithm = self.config("webapi/jwtauth/jwt_alg", store, "HS256")
        if algorithm not in HASHES or decode(parts[0]).get("alg") != algorithm:
            return None
        if not hmac.compare_digest(self.sign(f"{parts[0]}.{parts[1]}", algorithm).encode(), parts[2].encode()):
            return None
        claims = decode(parts[1])
        if claims.get("utypid") != CUSTOMER or claims.get("exp", 0) <= time.time():
            return None
        customer = self.db.one(
            """SELECT c.entity_id, c.group_id, c.website_id, r.revoke_before FROM customer_entity c
               LEFT JOIN jwt_auth_revoked r ON r.user_id = c.entity_id AND r.user_type_id = 3
               WHERE c.entity_id = :id AND c.is_active = 1""", id=claims.get("uid", 0))
        if not customer or (customer["revoke_before"] is not None and claims.get("iat", 0) <= customer["revoke_before"]):
            return None
        is_shared = self.config("customer/account_share/scope", store, "1") == "0"
        return customer if is_shared or customer["website_id"] == store["website_id"] else None

    def sign(self, body, algorithm="HS256"):
        # after a change of the key there are several, the last one signs; Magento makes it longer on both sides
        key = self.magento.crypt_key.split()[-1]
        left = (2048 - len(key)) // 2
        padded = "&" * left + key + "&" * (2048 - len(key) - left)
        return encode(hmac.new(padded.encode(), body.encode(), HASHES[algorithm]).digest())
