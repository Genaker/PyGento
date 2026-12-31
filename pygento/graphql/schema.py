"""The part of Magento's GraphQL schema that is answered here. The names and the types are Magento's."""
from graphql import build_schema

ROUTE = """
  relative_url: String
  redirect_code: Int!
  type: UrlRewriteEntityTypeEnum
"""
PRODUCT = """
  uid: ID!
  id: Int
  sku: String
  name: String
  page_layout: String
  url_key: String
  url_suffix: String
  stock_status: ProductStockStatus
  short_description: ComplexTextValue
  description: ComplexTextValue
  rating_summary: Float!
  review_count: Int!
  reviews(pageSize: Int = 20, currentPage: Int = 1): ProductReviews!
  related_products: [ProductInterface]
  upsell_products: [ProductInterface]
  crosssell_products: [ProductInterface]
  staged: Boolean!
  meta_title: String
  meta_description: String
  meta_keyword: String
  media_gallery: [MediaGalleryInterface]
  categories: [CategoryTree]
  small_image: ProductImage
  price_range: PriceRange!
  price_tiers: [TierPrice]
"""
TYPES = {
    "simple": ("SimpleProduct", ""), "virtual": ("VirtualProduct", ""), "bundle": ("BundleProduct", ""), "downloadable": ("DownloadableProduct", ""),
    "configurable": ("ConfigurableProduct", "configurable_options: [ConfigurableProductOptions] variants: [ConfigurableVariant]"),
    "grouped": ("GroupedProduct", "items: [GroupedProductItem]"),
}

SDL = f"""
type Query {{
  products(search: String, filter: ProductAttributeFilterInput, pageSize: Int = 20, currentPage: Int = 1, sort: ProductAttributeSortInput): Products
  categories(filters: CategoryFilterInput, pageSize: Int = 20, currentPage: Int = 1): CategoryResult
  categoryList(filters: CategoryFilterInput): [CategoryTree]
  route(url: String!): RoutableInterface
  cmsPage(id: Int, identifier: String): CmsPage
  cmsBlocks(identifiers: [String]): CmsBlocks
  storeConfig: StoreConfig
  availableStores(useCurrentGroup: Boolean): [StoreConfig]
  currency: Currency
}}

# In Magento these have a field for each attribute, others in every shop. Here they take any, and an unknown one is an error.
scalar ProductAttributeFilterInput
scalar ProductAttributeSortInput

input FilterEqualTypeInput {{ eq: String in: [String] }}
input CategoryFilterInput {{ ids: FilterEqualTypeInput category_uid: FilterEqualTypeInput }}

interface RoutableInterface {{ {ROUTE} }}
type RoutableUrl implements RoutableInterface {{ {ROUTE} }}
enum UrlRewriteEntityTypeEnum {{ CMS_PAGE PRODUCT CATEGORY }}

type Products {{
  total_count: Int
  items: [ProductInterface]
  page_info: SearchResultPageInfo
  aggregations(filter: AggregationsFilterInput): [Aggregation]
  sort_fields: SortFields
}}
type SearchResultPageInfo {{ current_page: Int page_size: Int total_pages: Int }}
input AggregationsFilterInput {{ category: AggregationsCategoryFilterInput }}
input AggregationsCategoryFilterInput {{ includeDirectChildrenOnly: Boolean }}
type Aggregation {{ attribute_code: String! count: Int label: String position: Int options: [AggregationOption] }}
type AggregationOption {{ count: Int label: String value: String! }}
type SortFields {{ default: String options: [SortField] }}
type SortField {{ label: String value: String }}

interface ProductInterface {{ {PRODUCT} }}
{"".join(f"type {name} implements ProductInterface & RoutableInterface {{ {ROUTE} {PRODUCT} {more} }}" for name, more in TYPES.values())}
enum ProductStockStatus {{ IN_STOCK OUT_OF_STOCK }}
type ComplexTextValue {{ html: String! }}
type GroupedProductItem {{ product: ProductInterface }}
type ConfigurableVariant {{ attributes: [ConfigurableAttributeOption] product: SimpleProduct }}
type ConfigurableAttributeOption {{ uid: ID! code: String value_index: Int label: String }}
type ConfigurableProductOptions {{
  uid: ID! attribute_uid: ID! attribute_id: String attribute_code: String position: Int label: String values: [ConfigurableProductOptionsValues]
}}
type ConfigurableProductOptionsValues {{ uid: ID label: String value_index: Int use_default_value: Boolean swatch_data: SwatchDataInterface }}
interface SwatchDataInterface {{ value: String }}
type ColorSwatchData implements SwatchDataInterface {{ value: String }}
type TextSwatchData implements SwatchDataInterface {{ value: String }}

type Money {{ value: Float currency: String }}
type PriceRange {{ minimum_price: ProductPrice! maximum_price: ProductPrice }}
type ProductPrice {{ regular_price: Money! final_price: Money! discount: ProductDiscount }}
type ProductDiscount {{ amount_off: Float percent_off: Float }}
type TierPrice {{ quantity: Float final_price: Money discount: ProductDiscount }}

interface MediaGalleryInterface {{ url: String label: String position: Int disabled: Boolean }}
type ProductImage implements MediaGalleryInterface {{ url: String label: String position: Int disabled: Boolean types: [String] }}
type ProductReviews {{ items: [ProductReview]! page_info: SearchResultPageInfo! }}
type ProductReview {{ nickname: String! summary: String! text: String! average_rating: Float! created_at: String! }}

type CategoryResult {{ items: [CategoryTree] page_info: SearchResultPageInfo total_count: Int }}
type CategoryTree implements RoutableInterface {{ {ROUTE}
  uid: ID!
  id: Int
  name: String
  level: Int
  position: Int
  path: String
  include_in_menu: Int
  display_mode: String
  page_layout: String
  meta_title: String
  meta_description: String
  image: String
  is_anchor: Int
  url_path: String
  url_suffix: String
  url_key: String
  breadcrumbs: [Breadcrumb]
  children_count: String
  children: [CategoryTree]
  product_count: Int
  products: CategoryProducts
}}
type CategoryProducts {{ total_count: Int }}
type Breadcrumb {{
  category_id: Int category_uid: ID! category_level: Int category_name: String category_url_path: String category_url_key: String
}}

type CmsPage implements RoutableInterface {{ {ROUTE}
  identifier: String
  url_key: String
  title: String
  content_heading: String
  page_layout: String
  meta_title: String
  meta_description: String
  meta_keywords: String
}}
type CmsBlocks {{ items: [CmsBlock] }}
type CmsBlock {{ identifier: String title: String }}

type StoreConfig {{
  id: Int
  code: String
  store_code: ID
  store_name: String
  store_sort_order: Int
  is_default_store: Boolean
  store_group_code: ID
  store_group_name: String
  is_default_store_group: Boolean
  website_id: Int
  website_code: ID
  website_name: String
  root_category_uid: ID
  locale: String
  base_currency_code: String
  default_display_currency_code: String
  welcome: String
}}
type Currency {{
  base_currency_code: String
  base_currency_symbol: String
  default_display_currency_code: String
  default_display_currency_symbol: String
  available_currency_codes: [String]
  exchange_rates: [ExchangeRate]
}}
type ExchangeRate {{ currency_to: String rate: Float }}
"""

schema = build_schema(SDL)
