from dataclasses import dataclass

from pygento.storefront.accounts import Accounts
from pygento.storefront.carts import Carts
from pygento.storefront.catalog import Catalog
from pygento.storefront.magento_api import MagentoApi
from pygento.storefront.payments import Payments
from pygento.storefront.settings import Settings


@dataclass
class Shop:
    """Everything that a request needs. `carts` and `accounts` are None without MAGENTO_URL."""

    magento: object
    settings: Settings
    catalog: Catalog
    payments: Payments
    carts: Carts | None = None
    accounts: Accounts | None = None

    @classmethod
    def of(cls, magento, settings, payments, api=None):
        shop = cls(magento, settings, Catalog(magento, settings.ai), Payments(payments, magento))
        api = api or (MagentoApi(settings.magento_url) if settings.magento_url else None)
        if api:
            shop.carts = Carts(api, magento.db, shop.payments)
        if api and magento.crypt_key:  # without the key a customer would see the prices of guests and pay others
            shop.accounts = Accounts(api)
        return shop

    def store(self, code=None):
        return self.magento.stores.get(code or self.settings.store or None)
