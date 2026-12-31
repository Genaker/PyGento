"""What the pages show and the JSON API answers."""

from pydantic import BaseModel, ConfigDict, EmailStr, Field


class Link(BaseModel):
    id: int
    name: str
    url: str


class MenuItem(Link):
    children: list["MenuItem"] = []


class Image(BaseModel):
    url: str
    label: str


class Price(BaseModel):
    regular: float
    final: float
    highest: float = Field(description="Differs from `final` when the variants have different prices")
    currency: str


class Card(BaseModel):
    id: int
    sku: str
    type: str
    name: str
    url: str
    image: str | None = None
    in_stock: bool
    price: Price
    rating: float = Field(description="Percent")
    review_count: int


class OptionValue(BaseModel):
    uid: str = Field(description="Send it as one of the `options` of a cart item")
    label: str
    color: str | None = None


class Option(BaseModel):
    code: str
    label: str
    values: list[OptionValue]


class Variant(BaseModel):
    sku: str
    options: list[str]
    price: Price
    in_stock: bool
    image: str | None = None


class Tier(BaseModel):
    quantity: float
    price: float


class Review(BaseModel):
    nickname: str
    title: str
    text: str
    rating: float
    created_at: str


class Product(Card):
    description: str
    short_description: str
    meta_title: str | None = None
    meta_description: str | None = None
    can_be_bought: bool = Field(description="False for types whose options only Magento's own page can show, such as bundles")
    gallery: list[Image]
    options: list[Option] = []
    variants: list[Variant] = []
    items: list[Card] = []
    tiers: list[Tier] = []
    reviews: list[Review] = []
    categories: list[Link] = []
    related: list[Card] = []
    upsell: list[Card] = []
    similar: list[Card] = Field([], description="The closest in meaning, with STOREFRONT_AI=1")
    bought_together: list[Card] = Field([], description="From the same orders, with STOREFRONT_AI=1")


class Category(Link):
    description: str = ""
    meta_title: str | None = None
    meta_description: str | None = None
    breadcrumbs: list[Link] = []
    children: list[Link] = []


class FilterOption(BaseModel):
    value: str
    label: str
    count: int


class Filter(BaseModel):
    code: str
    label: str
    options: list[FilterOption]


class Sort(BaseModel):
    value: str
    label: str


class Listing(BaseModel):
    items: list[Card] = []
    total: int = 0
    page: int = 1
    size: int = 12
    pages: int = 0
    sort: str = ""
    sorts: list[Sort] = []
    filters: list[Filter] = []


class CmsPage(BaseModel):
    identifier: str
    title: str
    heading: str | None = None
    content: str
    meta_title: str | None = None
    meta_description: str | None = None


class Route(BaseModel):
    type: str | None = Field(description="product, category or cms-page")
    id: int | None
    url: str
    redirect: int = Field(description="301 or 302 when the visitor must go to `url`, otherwise 0")


# cart


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class NewItem(Input):
    sku: str = Field(min_length=1, max_length=64)
    quantity: float = Field(1, gt=0, le=10000, allow_inf_nan=False)
    options: list[str] = Field([], max_length=20, description="`uid` of the chosen option values")


class Quantity(Input):
    quantity: float = Field(ge=0, le=10000, allow_inf_nan=False)


class Coupon(Input):
    code: str = Field(min_length=1, max_length=255)


class Address(Input):
    firstname: str = Field(min_length=1, max_length=255)
    lastname: str = Field(min_length=1, max_length=255)
    street: str = Field(min_length=1, max_length=255)
    city: str = Field(min_length=1, max_length=255)
    postcode: str = Field("", max_length=20)
    telephone: str = Field(min_length=1, max_length=50)
    country: str = Field(pattern="^[A-Z]{2}$")
    region_id: int | None = Field(None, description="For the countries that have a list of regions")
    region: str = Field("", max_length=255)


class Delivery(Input):
    """Where the order goes; the bill goes there too"""

    email: EmailStr | None = Field(None, description="Of a guest")
    address: Address


class ShippingChoice(Input):
    code: str = Field(pattern="^[^/]+/[^/]+$", max_length=255, description="`code` of one of the `shipping_methods`")


class PaymentChoice(Input):
    code: str = Field(min_length=1, max_length=255)
    data: dict[str, str] = Field({}, max_length=20, description="What an online payment needs, see the class of that payment")


class Method(BaseModel):
    code: str
    title: str
    amount: float = 0
    instructions: str = ""


class CartItem(BaseModel):
    uid: str
    sku: str
    name: str
    url: str
    image: str | None
    options: list[str]
    quantity: float
    price: float
    total: float
    problem: str | None = None


class Amount(BaseModel):
    label: str
    amount: float


class Cart(BaseModel):
    id: str
    email: str | None = None
    is_virtual: bool
    quantity: float
    items: list[CartItem]
    coupons: list[str]
    subtotal: float
    discounts: list[Amount]
    taxes: list[Amount]
    total: float
    currency: str
    address: Address | None = None
    shipping_methods: list[Method] = []
    shipping: Method | None = None
    payment_methods: list[Method] = []

    @property
    def problem(self):
        return next((one.problem for one in self.items if one.problem), None)


class Order(BaseModel):
    number: str


class Region(BaseModel):
    id: int
    name: str


class Country(BaseModel):
    id: str
    name: str
    regions: list[Region]


# customers


class Login(Input):
    email: EmailStr
    password: str = Field(min_length=1, max_length=256)


class NewCustomer(Login):
    firstname: str = Field(min_length=1, max_length=255)
    lastname: str = Field(min_length=1, max_length=255)


class Token(BaseModel):
    token: str


class OrderLine(BaseModel):
    name: str
    sku: str
    quantity: float


class PlacedOrder(BaseModel):
    number: str
    date: str
    status: str
    total: float
    currency: str
    items: list[OrderLine]


class Customer(BaseModel):
    firstname: str
    lastname: str
    email: str
    orders: list[PlacedOrder]
