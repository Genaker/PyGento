import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Settings:
    magento_url: str = ""  # without it there is a catalog, but no cart and no login
    secret: str = ""  # signs the session cookie
    public_url: str = ""  # https://shop.example, for canonical links and the sitemap
    store: str = ""  # code of the store view, the default one without it
    theme: str = ""  # folder with templates/ and static/ of your own
    secure_cookie: bool = True
    ai: bool = False  # similar products, products bought together and search by meaning

    def __post_init__(self):
        if self.magento_url and len(self.secret) < 32:
            raise ValueError("STOREFRONT_SECRET must have at least 32 characters, the same in every worker: openssl rand -hex 32")

    @classmethod
    def from_env(cls):
        return cls(
            magento_url=os.getenv("MAGENTO_URL", "").rstrip("/"),
            secret=os.getenv("STOREFRONT_SECRET", ""),
            public_url=os.getenv("STOREFRONT_URL", "").rstrip("/"),
            store=os.getenv("STOREFRONT_STORE", ""),
            theme=os.getenv("STOREFRONT_THEME", ""),
            secure_cookie=os.getenv("STOREFRONT_SECURE_COOKIE", "1") != "0",
            ai=os.getenv("STOREFRONT_AI", "0") == "1",
        )
