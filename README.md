# PyGento

[![Tests](https://github.com/Genaker/PyGento/actions/workflows/tests.yml/badge.svg)](https://github.com/Genaker/PyGento/actions/workflows/tests.yml)

Python for the Magento 2 database: [Magento's GraphQL](#graphql), a [storefront and a JSON API](#storefront-and-json-api),
models (SQLAlchemy) and a product importer.

**Works with MySQL, MariaDB and [Postgres](#postgres--postgento).**

## GraphQL

Magento's GraphQL for the catalog, answered by Python: the same questions, the same answers, without PHP. Products,
prices and categories come from Magento's database, lists, filters and search from the Elasticsearch or OpenSearch index
that Magento fills. Nothing is written and no table is changed.

```bash
pip install -r requirements.txt
uvicorn pygento.graphql.app:app --port 4100 --workers 4     # http://127.0.0.1:4100/graphql
```

```bash
curl http://127.0.0.1:4100/graphql -H 'Content-Type: application/json' -d '{"query":
  "{ products(filter: {category_id: {eq: \"21\"}}, pageSize: 12) { total_count items { sku name price_range { minimum_price { final_price { value } } } } } }"}'
```

It answers `products`, `categories`, `categoryList`, `route`, `cmsPage`, `cmsBlocks`, `storeConfig`, `availableStores`
and `currency`, by POST or GET, and knows the headers `Store` and `Authorization`. What it does not know is an error without
data, never half an answer, so a gateway can send that request to Magento.

| Setting | |
|---|---|
| `DB_DRIVER`, `DB_HOST`, ... | the database, as below |
| `OPENSEARCH_URL` | `http://user:password@host:9200`; without it the address from Magento's admin |
| `MAGENTO_CRYPT_KEY` | `crypt/key` of `app/etc/env.php`, to check the tokens of customers (`Authorization: Bearer ...`), who then get the prices of their group. Whoever has this key can log in as anybody: keep it secret |
| `DB_POOL` | database connections of one worker, 10 |
| `DB_PREPARED` | `0`: Postgres does not keep query plans, for an old PgBouncer in transaction mode |

Not here, ask Magento: cart, checkout and customer data, converted prices and prices with tax, several stocks (MSI), parts
of bundles and links of downloadable products, videos, Adobe Commerce.

### The library

One class for each feature of Magento, usable without GraphQL:

```python
from pygento import Magento

magento = Magento.connect()
store = magento.stores.get("default")
found = magento.search.find(store, categories=[21], filters={"color": ["49"]}, sort="price", with_filters=True)
products = magento.products.load(found["ids"], store, parts={"attributes": ["name", "url_key"], "rating": {}})
```

`stores`, `attributes`, `products`, `variants`, `prices`, `stock`, `images`, `reviews`, `categories`, `urls`, `cms`,
`customers`, `search`. A class of your own in place of one of them: `Magento.connect(prices=MyPrices)`.

### Performance

The same question to Magento (its open source build Mage-OS, on MySQL) and to PyGento, without any cache of whole
answers. One Mac, the demo store with 2,046 products, Magento in production mode on php-fpm with opcache and 8
processes, PyGento with 8 workers. The time is the median of 11 requests, the servers taking turns. "Requests per second": how many the server answers in a second while 8 clients ask at
once. Every answer was compared, there was no difference.

| MySQL 8.4 | Magento | PyGento | | Magento, requests per second | PyGento, requests per second |
|---|---|---|---|---|---|
| Product page with everything | 208 ms | 29 ms | 7x | 24/s | 156/s |
| 24 products | 106 ms | 17 ms | 6x | 45/s | 189/s |
| 24 products and all filters | 242 ms | 30 ms | 8x | 17/s | 96/s |
| 24 products with their 360 variants | 380 ms | 99 ms | 4x | 11/s | 33/s |
| Search with filters | 183 ms | 31 ms | 6x | 19/s | 95/s |
| Menu | 43 ms | 10 ms | 4x | 122/s | 539/s |

| PyGento on Postgres | | Requests per second |
|---|---|---|
| Product page with everything | 26 ms | 149/s |
| 24 products | 17 ms | 235/s |
| 24 products and all filters | 24 ms | 155/s |
| 24 products with their 360 variants | 85 ms | 45/s |
| Search with filters | 26 ms | 132/s |
| Menu | 7 ms | 641/s |

Why it is fast, and what to keep in mind:

- Everything is read for all products at once: 24 products need as many queries as 2. A test counts them.
- Only what the query asks for is read. 24 products are 6 queries, the whole product page is 37.
- Variants are the expensive part: about a third of that time is `graphql-core`, which is Python, putting 360 products
  into the answer. Ask for variants on the product page, not in lists.
- Settings, stores and attributes are remembered for 5 seconds in each worker. Prices, stock and products never are.
- A query text is parsed and checked once in each worker: send values as `variables`, not inside the text.
- Python uses one processor core for each worker: start as many workers as there are cores. Workers x `DB_POOL` must be
  below the connection limit of the database.
- PyMySQL is written in Python, psycopg 3 in C: the same rows are read faster from Postgres. Postgres also keeps the plan
  of a query that a connection has sent five times. Behind a PgBouncer older than 1.21 in transaction mode set
  `DB_PREPARED=0`.

`tests/test_same_as_magento.py` asks a real Magento and PyGento the same and compares every value; GitHub does it with
Magento 2.4.9 for every push. With your own store: `MAGENTO_GRAPHQL_URL=https://shop/graphql pytest tests/test_same_as_magento.py`.

## Storefront and JSON API

A shop for Magento's database, in Python: pages rendered on the server with [FastAPI](https://fastapi.tiangolo.com) and
Jinja2, [HTMX](https://htmx.org) for the parts that change, and a JSON API on the same classes. No build step, no
JavaScript framework, and every form works without JavaScript.

```bash
pip install -r requirements.txt
export MAGENTO_URL=https://magento.example            # carts, orders and logins are Magento's own
export MAGENTO_CRYPT_KEY=...                          # crypt/key of app/etc/env.php
export STOREFRONT_SECRET=$(openssl rand -hex 32)
uvicorn pygento.storefront.app:app --port 4100 --workers 4
```

One server answers the pages, the JSON API at `/api` (described at `/api/docs`) and [GraphQL](#graphql) at `/graphql`.

**Who does what.** The catalog is read by Python: products, prices and categories from Magento's database, lists, filters
and search from the search index that Magento fills. Carts, totals, orders and logins are asked of Magento through its
own GraphQL, so its taxes, coupons, cart rules, stock and modules stay in force and an order is a normal Magento order.
Nothing is written to the database and no table is changed. Without `MAGENTO_URL` the shop is a catalog without a cart.

| Pages | |
|---|---|
| `/`, `/women/tops-women.html`, `/olivia-1-4-zip-light-jacket.html`, `/about-us` | home, categories, products and CMS pages at the addresses of Magento (`url_rewrite`), with its redirects |
| `?color=49&price=10-20&product_list_order=price&p=2` | filters, sort and pages, as Magento names them |
| `/catalogsearch/result?q=bag` | search |
| `/checkout/cart`, `/checkout`, `/checkout/payment`, `/checkout/success` | cart with coupons, then address, delivery and payment |
| `/customer/account`, `/customer/account/login`, `/customer/account/create` | login, new account, the customer's orders |
| `/sitemap.xml`, `/robots.txt` | for search engines; pages have canonical links and schema.org data |

| Setting | |
|---|---|
| `MAGENTO_URL` | Magento itself, reached from this server |
| `MAGENTO_CRYPT_KEY` | needed for logins: a customer gets the prices of the customer group |
| `STOREFRONT_SECRET` | signs the session cookie; at least 32 characters, the same in every worker |
| `STOREFRONT_URL` | the public address, for canonical links and the sitemap |
| `STOREFRONT_STORE` | code of the store view; the default one without it |
| `STOREFRONT_THEME` | a folder with your own `templates/` and `static/` |
| `STOREFRONT_SECURE_COOKIE` | `0` only on a computer without https |
| `STOREFRONT_AI` | `1` turns on similar products, products bought together and search by meaning, see [AI features](#ai-features) |

### JSON API

The pages and the API call the same classes, so they cannot answer differently. The API keeps nothing between requests:
the cart is in the address, the customer in `Authorization: Bearer <token>`, the store view in the header `Store`.

```bash
curl 'http://127.0.0.1:4100/api/products?category=23&color=49&sort=-price&size=24'
curl  http://127.0.0.1:4100/api/products/MH01
curl -X POST http://127.0.0.1:4100/api/carts                                          # {"id": "..."}
curl -X POST http://127.0.0.1:4100/api/carts/$ID/items -H 'Content-Type: application/json' \
     -d '[{"sku": "MH01", "quantity": 1, "options": ["Y29uZmlndXJhYmxlLzkzLzQ5", "Y29uZmlndXJhYmxlLzE0NC8xNjY="]}]'
```

| | |
|---|---|
| `GET /api/menu`, `/api/categories/{id}`, `/api/pages/{identifier}`, `/api/route?url=` | navigation and content |
| `GET /api/products`, `/api/products/{sku}` | a category, a search or the newest; a product with options, variants, gallery, reviews |
| `POST /api/carts`, `GET /api/carts/{id}` | a new cart, the cart |
| `POST .../items`, `PATCH`/`DELETE .../items/{uid}`, `PUT`/`DELETE .../coupon` | what is in it |
| `PUT .../delivery`, `PUT .../shipping`, `PUT .../payment`, `POST .../order` | the checkout |
| `POST /api/customers`, `POST /api/customers/token`, `GET /api/customers/me`, `POST .../merge` | customers |

Every cart request answers the whole cart with Magento's totals. A mistake is `{"detail": ...}` with 404, 401 or 422;
503 means that Magento or the search engine did not answer.

### Payments

The shop offers the ways to pay that need nothing from the customer: check or money order, bank transfer, cash on
delivery and orders that cost nothing, with the instructions from Magento's admin. A method that Magento offers and
nobody handles here is not shown.

A payment provider is one class. The checkout, the JSON API and the content security policy take it from there:

```python
from pygento import Magento
from pygento.storefront.app import create_app
from pygento.storefront.payments import OFFLINE, Payment

class MyPay(Payment):
    code = "mypay"                      # of its module in Magento, which takes the money
    hosts = ("https://pay.example",)    # where its page and its scripts are

    def begin(self, cart, return_url, cancel_url):
        return create_session(cart.total, cart.currency, return_url, cancel_url).url   # the customer pays there

    def data(self, answer):             # what the provider sent back, for Magento's module
        return {"mypay": {"session": answer.get("session", "")}}

app = create_app(Magento.connect(), payments=[*OFFLINE, MyPay()])
```

The order is placed only for the total that the customer has seen: if the cart changed meanwhile, the customer is asked
to look again.

### A theme

`STOREFRONT_THEME=/path/to/theme`: a template or a file in the theme's `templates/` or `static/` is used in place of
ours, everything else stays. Colors, corners and the font are variables at the top of `shop.css`.

```html
{# theme/templates/parts/logo.html: the logo of every page; theme/static/logo.svg is the picture #}
<a href="/"><img src="{{ static("logo.svg") }}" alt="My shop" width="140" height="32"></a>
```

### Safety

- A form sent from another site in the name of a visitor is refused: the browser says where a request comes from
  (`Sec-Fetch-Site`, `Origin`).
- The session is a signed cookie, `HttpOnly`, `SameSite=Lax`, `Secure`; a login starts a new one. It holds the cart id
  and the customer's token, and no prices.
- Scripts run only from the shop's own files and from the hosts of its payments (Content-Security-Policy). The texts of
  the admin (descriptions, CMS pages) are shown as the admin wrote them, as in Magento.
- An order is never sent twice. When Magento does not answer in time, the customer is told to look in the e-mail first.
- What breaks inside is logged and not shown.

### How fast the pages are

The same page from Magento's own Luma theme (the open source build Mage-OS, on MySQL) and from PyGento. One Mac, the demo store with 2,046 products, Magento in production mode on php-fpm with opcache and 8
processes and without full page cache, PyGento with 8 workers and no page cache either. The time is the median of 11
requests, the servers taking turns. "Pages per second": how many pages the server sends in a second while 8 visitors ask at once.

| MySQL 8.4 | Luma | PyGento | | Luma, pages per second | PyGento, pages per second | Luma HTML | PyGento HTML |
|---|---|---|---|---|---|---|---|
| Home page | 56 ms | 13 ms | 4x | 95/s | 317/s | 108 KB | 6 KB |
| Category, 12 products and filters | 202 ms | 25 ms | 8x | 23/s | 151/s | 241 KB | 19 KB |
| Category with a filter | 315 ms | 26 ms | 12x | 16/s | 155/s | 241 KB | 18 KB |
| Configurable product | 135 ms | 25 ms | 5x | 37/s | 199/s | 105 KB | 13 KB |
| Search | 221 ms | 34 ms | 7x | 18/s | 116/s | 184 KB | 26 KB |
| CMS page | 53 ms | 4 ms | 14x | 102/s | 1316/s | 35 KB | 3 KB |

| PyGento on Postgres | | Pages per second |
|---|---|---|
| Home page | 11 ms | 345/s |
| Category, 12 products and filters | 20 ms | 182/s |
| Category with a filter | 19 ms | 196/s |
| Configurable product | 25 ms | 224/s |
| Search | 22 ms | 154/s |
| CMS page | 4 ms | 1293/s |

What to keep in mind:

- These are the pages of the catalog. Adding to the cart and the checkout wait for Magento and are as fast as Magento.
- The pages are small: one stylesheet of 9 KB, HTMX (17 KB gzipped) and a script of 3 KB, against Luma's RequireJS
  bundle. The browser has much less to do, which the table does not show.
- A list asks the search engine once, with the counts of all filters. Under many clients the search engine becomes the
  limit: when its queue is full it refuses, and the page is a 503. Give it enough threads, or put a page cache in front.
- More products on a page need no more queries: a test counts them.
- The menu and the footer block are remembered for a minute, settings and attributes for 5 seconds, the sitemap for 10 minutes, in each
  worker. Prices, stock and products never are.
- Pages are sent with `Cache-Control: private`, because the cart number and the customer's prices are in them. A page
  cache for guests has to leave out requests with the cookie `shop`.

### Not here

Wishlist, compare, reviews form, newsletter, address book and password reset; bundles, downloadable products and
products with custom options are shown, and bought on Magento's own page; online payments until their class is written;
converted prices and prices with tax, several stocks (MSI), Adobe Commerce. Widgets in CMS texts are PHP classes of
Magento and leave nothing; links, pictures and blocks are rendered.

## AI features

Three features that the shop learns from its own catalog and orders. They are ready-made: one setting turns them on.

| Feature | Where a shopper sees it | What it is made of |
|---|---|---|
| Similar products | the product page, `similar` in `/api/products/{sku}` | the names and descriptions of the products, compared by meaning |
| Search by meaning | "Close in meaning" on the search page, `/api/meaning?q=` | the same; "something to carry a laptop to work" finds bags |
| Bought together | the product page, `bought_together` in `/api/products/{sku}` | Magento's own orders of the last year |

```bash
pip install -r requirements-ai.txt    # fastembed and numpy
python -m pygento.ai                  # the indexer: reads the catalog and the orders once
STOREFRONT_AI=1 uvicorn pygento.storefront.app:app --port 4100 --workers 4
```

How each one is made:

- Similar products and search by meaning use vectors. The model reads the name and the description of a product and
  turns them into 384 numbers; products, and the words of a shopper, are close when their numbers are close.
- Bought together does not use the model. One query over `sales_order_item` counts which products were in the same
  orders of the last year; the most frequent come first.

The model is local. It is a small open model (`BAAI/bge-small-en-v1.5`, 64 MB) that runs on the processor of the
server: no key, no other service, and no text of the shop leaves the server. It is for English shops. For other languages
set `model` of your `Meaning` class to a multilingual open model; it runs locally in the same way.

On a small test (12 products of the demo store, 12 questions of shoppers) the local model put the right product
first 11 times and Google's `gemini-embedding-001` 12 times; the local model answered in 6 ms, the cloud one in about
310 ms.

It works like an indexer, so the pages stay fast. The heavy part runs ahead of time: the indexer turns every product
into a row of numbers and saves them in a file that all workers read, and reads which products share orders. A page
then only looks into what is ready. Only the search by meaning asks the model, once, for the words of the shopper.

| The indexer, on a laptop with an ordinary Intel processor, no graphics card | Time |
|---|---|
| The model is loaded into memory | 1.3 s, once for a process |
| One product is turned into numbers | 20 ms |
| The demo catalog, 187 products | 3.8 s: 49 products a second |
| 10,000 products, estimated | about 3.5 min |
| 100,000 products, estimated | about 33 min the first time, 154 MB of memory |

| On a page of the shop | Time |
|---|---|
| Similar products of a product | 0.1 ms, without the model and without the database |
| Bought together of a product | under 0.01 ms |
| The model, for the words of one search | 5 ms |
| A product page: without AI, with both blocks | 11 ms, 15 ms (the cards of twelve more products) |
| A search page: without AI, with "Close in meaning" | 30 ms, 36 ms |

The times depend on the server: a newer processor is faster, a graphics card many times faster. None is needed.

Run the indexer at night, when there are no shoppers: `0 3 * * * python -m pygento.ai`. Only the products whose
name or description changed are given to the model again, the others keep their numbers, so after the first night
it takes seconds. Without cron the shop notices a changed product within ten minutes and learns in the background.
A page never waits: while the catalog is learned for the first time the blocks are simply not shown. Magento's
tables are only read.

### Only the AI indexers, for the shop you already have

The storefront is not needed for this. PyGento can run beside a Magento or Laragento shop only as its AI indexer: it
reads the database, learns, and writes the answers as files that any shop can show.

```bash
pip install -r requirements.txt -r requirements-ai.txt
python -m pygento.ai /var/www/shop/var/ai     # from cron, at night
```

For every store view it writes `default-similar.json` and `default-bought-together.json`:
`{"14": [12, 13, 8, 2, 4, 7]}` is the id of a product and the ids of the products to show with it, the best first.
A file is put in place whole, so the shop never reads half of it. For search by meaning the shop asks the JSON API,
`/api/meaning?q=`, which can run as a small service of its own.

| Setting | |
|---|---|
| `AI_CACHE` | the folder of the index file, the temporary folder of the system without it |
| `AI_MODELS` | the folder where the model is kept after the first download |

In your own code they are two features of the library, like the others:

```python
from pygento import Magento

magento = Magento.connect()
store = magento.stores.get()
bag = magento.products.id_of("24-MB01")

magento.meaning.similar([bag], store)            # {14: [12, 13, 8, ...]}, any number of products at once
magento.meaning.find("something warm for running in winter", store)   # [ids]
magento.bought_together.of([bag], store)         # {14: [ids]}, the most frequent first
```

A model of your own goes in place of ours in one method: `class MyMeaning(Meaning)` with `embed(texts)`, then
`Magento.connect(meaning=MyMeaning)`. Sixteen tests in `tests/test_ai.py` cover the library, the pages and the API on
MySQL and Postgres; one of them asks the real model.

## The first JSON API (`test_fastapi.py`)

PyGento provides a FastAPI-based HTTP API for product and attribute queries (see `test_fastapi.py`).

### Installation: Fixing `bash: uvicorn: command not found`

If you see this error when starting the server:

```
bash: uvicorn: command not found
```

You need to install `uvicorn`:

```bash
pip install uvicorn
```

Or, if you use Python 3:

```bash
pip3 install uvicorn
```

### Running the FastAPI Server (Development)

Start the server with:

```bash
uvicorn test_fastapi:app --reload
```

- The `--reload` flag enables auto-reload on code changes (development only).
- By default, the server runs on `http://127.0.0.1:8000`.

### Accessing the API

Visit:
- [http://127.0.0.1:8000/products](http://127.0.0.1:8000/products) for product listing
- [http://127.0.0.1:8000/docs](http://127.0.0.1:8000/docs) for interactive Swagger UI

#### Example Query:
```
curl 'http://127.0.0.1:8000/products?limit=1&with_attributes=true&store_id=0'
```

---

## FastAPI Production Settings

For production deployments:

- **Never use `--reload` in production.**
- Use a process manager (e.g., `systemd`, `supervisord`, or Docker).
- Run with multiple workers for concurrency:

```bash
uvicorn test_fastapi:app --host 0.0.0.0 --port 8000 --workers 4
```

- Consider using a reverse proxy (e.g., Nginx) in front of Uvicorn for SSL, compression, and security.
- Set environment variables for DB and app secrets securely.
- Monitor logs and set up error reporting for production stability.

See [FastAPI deployment docs](https://fastapi.tiangolo.com/deployment/) for more details.
Python module to work with Magento Database directly without using the Magento 2 core

<img src="https://github.com/Genaker/PyGento/blob/main/PyGento.PNG?raw=true" alt="PyGento" width="600"/>

PyGento is built on top of SQLAlchemy, providing a clean, Pythonic interface to Magento's database.

## Features

- **Unified Interface**: Works with both Magento Community and Enterprise editions
- **Type Annotations**: Full type hints for better IDE support and code reliability
- **Modern Python**: Built with Python 3.10+ and SQLAlchemy 2
- **Enterprise Support**: Handles the differences between Community and Enterprise editions transparently

## Installation

1. Clone the repository:
   ```bash
   git clone https://github.com/yourusername/PyGento.git
   cd PyGento
   ```

2. Install dependencies:
   ```bash
   pip install -r requirements.txt
   ```

3. Configure your database connection by copying `.env.example` to `.env`
   and pointing it at a real Magento 2 database (for Postgres see
   [Postgres / PostGento](#postgres--postgento)):
   ```ini
   DB_DRIVER=mysql
   DB_HOST=localhost
   DB_PORT=3306
   DB_NAME=magento
   DB_USER=magento
   DB_PASSWORD=magento
   DB_CHARSET=utf8mb4
   MAGENTO_EDITION=community
   ```
   `.env` itself is gitignored -- it used to be committed with real-looking
   (if only ever locally-used) credentials in it, which is exactly the
   kind of thing `.gitignore` exists to prevent regardless of whether the
   specific values were ever actually sensitive.

## Postgres / PostGento

PyGento also works with a Magento database on Postgres, made by PostGento
(Magento Open Source with Postgres instead of MySQL). MySQL/MariaDB stays the
default.

### Start Postgres

Any Postgres 16 or newer will do. To start one in Docker:

```bash
docker run -d --name magento-postgres \
  -e POSTGRES_USER=magento -e POSTGRES_PASSWORD=magento -e POSTGRES_DB=magento \
  -p 127.0.0.1:5432:5432 -v magento-postgres:/var/lib/postgresql postgres:18-alpine

docker exec magento-postgres pg_isready -U magento   # "accepting connections"
```

The database is empty now. Magento creates its tables there when you install it with
[PostGento](https://github.com/Genaker/postgento), the module that runs Magento on Postgres. If you already have such
a store, skip this step and use its address.

### Connect PyGento

The settings in `.env`:

```ini
DB_DRIVER=postgres
DB_HOST=localhost
DB_PORT=5432
DB_NAME=magento
DB_USER=magento
DB_PASSWORD=magento
MAGENTO_EDITION=community
```

`DB_DRIVER` is `mysql` (the default) or `postgres`. Without `DB_PORT` the port
is 3306 or 5432. `DB_CHARSET` is only used for MySQL. In Magento's
`app/etc/env.php` the port is a part of the host (`db:5432`); here they are two
settings.

```bash
pip install -r requirements.txt   # includes psycopg 3, the Postgres driver
uvicorn app:app --reload          # http://localhost:8000
```

### What is the same and what is not

The models, the storefront (`app.py`), the JSON API (`test_fastapi.py`) and the
importer are the same for both databases. The few differences are in
`utils/dialect.py`: `INSERT ... ON CONFLICT DO UPDATE` instead of
`ON DUPLICATE KEY UPDATE`, new ids from `RETURNING`, and the `citext` type of
SKUs and emails: in the models these 15 columns are `CaseInsensitive(64)`, so `Product.sku == "24-mb01"` finds
`24-MB01` on Postgres as it does on MySQL.

`tests/test_postgres.py` compares the two: every model reads its first row on
both, 36 models (products, categories, stock, prices, orders, customers, ...)
return the same rows, all attributes of all products and categories are equal,
the servers answer the same, and the importer writes the same rows. Both
databases must hold the same store:

```bash
export MAGENTO_EDITION=community
export TEST_MYSQL_URL=mysql+pymysql://user:password@127.0.0.1:3306/magento
export TEST_POSTGRES_URL=postgresql+psycopg://user:password@127.0.0.1:5432/magento
pytest tests/test_postgres.py                # only reads
TEST_WRITE=1 pytest tests/test_postgres.py   # also imports, use throwaway databases
```

What to know when you write your own queries for Postgres:

- After an error call `session.rollback()`; until then every query of the
  session fails.
- Rows come in no particular order without `order_by()`, and empty values
  (`NULL`) sort last, not first.
- Compare text columns with text: `CoreConfigDatum.value == "1"`, not `== 1`.
- Only SKUs, emails and similar columns ignore case.

Not supported or not tested on Postgres:

- Creating tables from the models (`metadata.create_all()`): they use MySQL types
  and default values. Magento creates its tables itself.
- Adobe Commerce (`MAGENTO_EDITION=enterprise`) was not tested.
- `test.py`, an old script with a MySQL address written in it.

## Magmi-Style Bulk Import

```bash
python import_products.py path/to/products.csv --batch-size 500
```

`import_products.py`: the same shape (and the same fix) as every other
importer in this benchmark family (GoGento, gogento-rust, laragento) --
parse a CSV, resolve SKUs, bulk-insert new entities (relying on
MySQL/InnoDB's consecutive-auto-increment-lock guarantee for a multi-row
insert), bucket attribute values by EAV backend_type, and batch-upsert
each of the 5 `catalog_product_entity_*` value tables via SQLAlchemy's
MySQL-dialect `insert().on_duplicate_key_update()` -- one explicit
transaction per table, never a per-row ORM model save. On Postgres the
same steps use `RETURNING` and `ON CONFLICT DO UPDATE`.

**Benchmark** (`/usr/bin/time -l`, same 1000-row/13-attribute CSV
gogento-rust's own Go-vs-Rust benchmark uses, same real Magento database
laragento's and the plain-PDO/Magento-bootstrap PHP scripts in
gogento-rust's `bench/` run against):

| | Import time | Max RSS |
|---|---|---|
| PHP, plain PDO + Magento bootstrap (no ORM) | 2.90s | 35.2 MB |
| Laravel, Eloquent `upsert()` | ~4.4s | 50.5 MB |
| **PyGento, SQLAlchemy Core `upsert`** | **~4.5s** | **42.4 MB** |
| PHP, Magento's own `Model::save()` per row | 120.6s | 66.7 MB |

Properly batched (unlike `Model::save()`), so it avoids that 41x-scale
penalty almost entirely, and lands within noise of Laravel's Eloquent
`upsert()` on the identical statement shape against the identical
database (three back-to-back runs of each: 4.29s/4.55s median, ~6% apart)
-- checked directly, not assumed: a `general_log` capture of the actual
SQL confirmed `insert(table).values(chunk).on_duplicate_key_update(...)`
compiles to one genuine multi-row `INSERT ... ON DUPLICATE KEY UPDATE`
per chunk, not N separate statements, so there was no batching bug to
find. An *earlier* version of this number (8.68s) was a measurement
artifact, not a real result -- it compared runs from separate sessions
against a shared, actively-used database whose load varies a lot run to
run; left as a note in gogento-rust's README as a reminder that only
back-to-back, same-session runs are actually comparable on a shared DB.
See the top-level `gogento-rust` repo's README for the full
Go/Rust/PHP/Laravel/Python comparison this benchmark is part of.

## The first storefront (`app.py`)

The shop is [pygento/storefront](#storefront-and-json-api). `app.py` is the earlier demo of three pages, kept for the
benchmarks it belongs to.

```bash
uvicorn app:app --reload
```

`app.py`: a small FastAPI app with the same three routes the Go, Rust, and
Laravel reimplementations in this benchmark family each have --
`/` (catalog stats), `/category/{id}` (paginated product grid), and
`/product/{id}` (detail page with breadcrumbs) -- rendered via Jinja2
templates in `templates/`. Backed by `utils/eav.py`, a small "flatten this
entity's EAV attributes into a dict" helper with a batch-first API
(`flatten_products()` fetches N entities in one query per value table,
not one query per table *per* entity) -- written batch-first deliberately,
after the sibling laragento project's `CategoryController` was found to
have exactly that N+1 bug in its per-product `flattenProduct()` loop; see
"Bugs Found and Fixed" below for what was actually wrong in *this*
codebase.

This is a separate, real entrypoint from `test_fastapi.py` (an earlier
ad-hoc JSON-API + demo script despite the filename, not this project's
storefront).

## Quick Start

```python
from models import init_db, Session
from utils.database import DatabaseConnection

# Initialize database connection
db_conn = DatabaseConnection()
engine, Session = init_db(db_conn.get_connection_string())

# Create a session
session = Session()

# Example query (once models are defined)
# products = session.query(CatalogProductEntity).limit(10).all()
# for product in products:
#     print(product.sku)

# Close the session
session.close()
```

## Testing

```bash
pip install -r requirements.txt   # includes pytest and httpx now
pytest
```

GitHub runs all tests for every push and pull request (`.github/workflows/tests.yml`): on MySQL 8.4, on Postgres 18, and a
comparison of both, with the same Magento demo store in each. A real Magento 2.4.9 is installed there too: PyGento's GraphQL
must answer what Magento answers, and a guest and a customer buy in the Python shop, through the pages and through the
JSON API (`tests/test_storefront_live.py`). The store can be downloaded for tests on your computer:
[demo-store](https://github.com/Genaker/postgento/releases/tag/demo-store).

17 tests in `tests/`, against the real database (MySQL or Postgres, see
`DB_DRIVER`), skipping gracefully
(`pytest.skip`, not a failure) if it isn't reachable -- the same
convention GoGento's, gogento-rust's, and laragento's own DB-touching
tests use, since there's no disposable schema here to spin up in CI.
Coverage: the storefront's three routes (happy path, 404s, a 422 for a
malformed path param), the import command's create/reimport/failure
paths, `utils/eav.py`'s batching, and `tests/test_models.py`, which is
specifically regression coverage for the bugs below -- every one of them
would have been caught by these tests before they ever reached a real
Community Edition install. `tests/test_database_settings.py` needs no database,
and `tests/test_postgres.py` compares MySQL with Postgres, see
[Postgres / PostGento](#postgres--postgento).

`tests/test_models_on_database.py` tries every model of `models/` on the real store, on MySQL and on Postgres: its
table is there (only tables of extensions such as MSI, Amazon or dotdigital may be missing), every column of the model is
a column of the table, a row is read, and every relation of that row loads. It also checks a product with its values,
websites and pictures, a variant with its configurable product, an order with its item, address and payment, and that a
model writes (inside a transaction that is rolled back).

`test.py`, `test_cli.py`, `test_db.py`, and `test_fastapi.py` at the repo
root predate this suite and aren't pytest tests despite the name --
they're ad-hoc scripts you run directly with `python <name>.py` to poke
at the database or the old JSON API by hand. Left as-is; `tests/` is the
real, automated suite.

## Bugs Found and Fixed

- **`.env` was committed to git.** Removed from tracking, added a real
  `.gitignore`, and a committed `.env.example` with the same placeholder
  values takes its place. The values themselves were only ever local
  defaults (`magento`/`magento`), but tracking `.env` at all is exactly
  the habit that leaks real credentials the day someone reuses this
  pattern with a real password.
- **Three hardcoded `'row_id'` literals in `models/catalog.py` broke
  Community Edition entirely.** This file has a real, working
  `MAGENTO_EDITION` toggle (`_prd_entity_col`/`_cat_entity_col`,
  resolved per-column via `locals()[...]`) meant to switch every
  attribute-table's entity column between `entity_id` (CE) and `row_id`
  (EE) -- but three places short-circuited it: the top-level
  `catalog_product_entity_media_gallery_value_to_entity` table (both its
  `Column` and its `Index` hardcoded `'row_id'`), and the `Index`
  definitions on `CatalogProductEntityGallery` and
  `CatalogProductEntityMediaGalleryValue`. Importing `models.catalog` at
  all raised `KeyError: 'row_id'` under `MAGENTO_EDITION=community`,
  against a real CE database where that column is named `entity_id`.
- **A copy-paste bug in `CatalogProductEntity.text` and `.intager`.**
  Both properties branch on `is_enterprise` to pick the right join column
  for their relationship to `CatalogProductEntityText`/`Int` -- but in
  both properties, the `else` (Community) branch was copy-pasted from the
  `if` (Enterprise) branch and still said `row_id` instead of `entity_id`.
  Every other attribute-table relationship on the same class (`varchar`,
  `decimal`, `datetime`) has the correct `else` branch; only these two
  didn't. Surfaced as `AttributeError: ... does not have a mapped column
  named 'row_id'` the moment SQLAlchemy tried to configure the mapper --
  not at import time, which is presumably why it went unnoticed.

None of these are found in `models/eav.py`, `models/store.py`, etc.
directly -- `models/catalog.py` keeps its own self-contained copies of
`EavAttribute` and `Store` rather than importing them (each of this
project's 77 model files creates its own independent
`declarative_base()`, so cross-file `relationship("ClassName")` string
lookups wouldn't resolve; every file is written to be self-sufficient
instead). That's an unusual choice worth knowing about if you ever add a
model that needs to reference a class defined in a different file, but it
isn't itself a bug -- `test_every_model_module_is_importable` in
`tests/test_models.py` confirms all 77 files still load cleanly on their
own.

## Models

PyGento organizes models by functionality, with each module containing related models:

- `models/catalog.py`: Product and category models
- `models/sales.py`: Order and invoice models
- `models/customer.py`: Customer and address models
- `models/checkout.py`: Cart and quote models

## License

MIT

# Models Structure 

Python abstraction over magento database has multiple Models per file vs Magento one file per Class 

Python is not exclusively class-based - the natural unit of code decomposition in Python is the module. Modules are just as likely to contain functions (which are first-class objects in Python) as classes. In PHP Magento, the unit of decomposition is the class. PyGento hes several models per file. each model represent DB table. One PyGento model file contains all the classes for e-Commerce function (Catalog, Sales, Customer, Quote, Inventory).

Python is much more expressive than Magento, and if you restrict yourself to one class per file (which Python does not prevent you from doing) you will end up with lots of very small files - more to keep track of with very little benefit.

# Database Connection 

```
from sqlalchemy import create_engine
engine = create_engine('mysql+pymysql://root:******@127.0.0.1/magento2')
engine.connect()
```

The same for Postgres:

```
engine = create_engine('postgresql+psycopg://magento:******@127.0.0.1:5432/magento')
```

To make it simple, we configure it to JSON and use it, and read config.json or YML from the original config

```
php -r '$x = include("app/etc/env.php"); echo json_encode($x);' > config.json
```

# Load Magento Model 

```
from models.catalog import CatalogProductEntity as Product

products = db.query(Product).all()

for product in products:
    print ("Product:", product.__dict__) 
    print ("Product Sku:", product.sku) 
```
## Magento/Adobe Commerce edition PyGento(Pythone) Support 
If you have any issues or requires Magento Enterprise (Adobe Commerce/MSI) Version package, please, create a ticket or drop me email at: yegorshytikov@gmail.com

# Tables relations 

## Many To One
Many to one places a foreign key in the parent table referencing the child. relationship() is declared on the parent, where a new scalar-holding attribute will be created:
```
class Parent(Base):
    __tablename__ = 'parent'
    id = Column(Integer, primary_key=True)
    child_id = Column(Integer, ForeignKey('child.id'))
    child = relationship("Child")

class Child(Base):
    __tablename__ = 'child'
    id = Column(Integer, primary_key=True)
```
Bidirectional behavior is achieved by adding a second relationship() and applying the relationship.back_populates parameter in both directions:

```
    __tablename__ = 'parent'
    id = Column(Integer, primary_key=True)
    child_id = Column(Integer, ForeignKey('child.id'))
    child = relationship("Child", back_populates="parents")

class Child(Base):
    __tablename__ = 'child'
    id = Column(Integer, primary_key=True)
    parents = relationship("Parent", back_populates="child")
```
Alternatively, the relationship.backref parameter may be applied to a single relationship(), such as Parent.child:
```
class Parent(Base):
    __tablename__ = 'parent'
    id = Column(Integer, primary_key=True)
    child_id = Column(Integer, ForeignKey('child.id'))
    child = relationship("Child", backref="parents")
```

## Selectin Relations Load
The most useful loader in modern SQLAlchemy is the selectinload() loader option. This option solves the most common form of the “N plus one” problem which is that of a set of objects that refer to related collections. selectinload() will ensure that a particular collection for a full series of objects are loaded up front using a single query. It does this using a SELECT form that in most cases can be emitted against the related table alone, without the introduction of JOINs or subqueries, and only queries for those parent objects for which the collection isn’t already loaded. Below we illustrate selectinload() by loading all of the User objects and all of their related Address objects; while we invoke Session.execute() only once, given a select() construct, when the database is accessed, there are in fact two SELECT statements emitted, the second one being to fetch the related Address objects:

```
from sqlalchemy.orm import selectinload
stmt = (
  select(User).options(selectinload(User.addresses)).order_by(User.id)
```

# Async engine 
Initialize the new SQLAlchemy engine with create_async_engine() and create an async session maker by passing it the new AsyncSession class:
```
from sqlalchemy.ext.declarative import declarative_base
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.orm import sessionmaker


DATABASE_URL = "postgresql+asyncpg://postgres:postgres@localhost/asyncalchemy"


engine = create_async_engine(DATABASE_URL, echo=True)
Base = declarative_base()
async_session = sessionmaker(
    engine, class_=AsyncSession, expire_on_commit=False
)
```

# Models or the library's SQL

The storefront, the JSON API and GraphQL read through the `pygento` library, which sends its own SQL, each kind in the
class of its topic (`Products`, `Prices`, `Urls`, ...). The models are for scripts, imports and writing. The same seven
values of the same 24 products, read three ways (median, on one computer):

| How | Queries | MySQL | Postgres |
|---|---|---|---|
| The library: `magento.attributes.values(ids, codes, store_id)` | 1 | 2.7 ms | 1.2 ms |
| Models, only the wanted rows: `session.query(CatalogProductEntityVarchar).filter(...)` for each value table | 3 | 5.6 ms | 3.5 ms |
| Models, the relations loaded together: `.options(selectinload(Product.varchar), ...)` | 4 | 8.3 ms | 5.6 ms |
| Models, the relations of each product one by one: `product.varchar`, `product.decimal`, `product.intager` | 73 | 45.3 ms | 34.0 ms |

For a list of products load the relations together, as in the third row: without `selectinload` every product asks for
each of its value tables.

# Performace
According to the performace test, PyGento returns 1-20 order data in 1ms when Magento requires 200+ ms
Return 100 products with all data: Execution Time 0.07084512710571289 seconds in the debug mode and 0.05914497375488281 seconds in production mode
Array Generate and Json Execution Time 0.008681297302246094 seconds
```
Select Execution Time 0.05763673782348633 seconds
Transponder Execution Time 0.0041141510009765625 seconds
Json Execution Time 0.004602909088134766 seconds
Request Execution Time 0.0689239501953125 seconds
```
for 10 product this results is:
```
Select Execution Time 0.013299703598022461 seconds
Transponder Execution Time 0.0005435943603515625 seconds
Json Execution Time 0.0006403923034667969 seconds
Request Execution Time 0.016859769821166992 seconds
```
For 1000 products result is: 
```
Select Execution Time 0.8228793144226074 seconds
Transponder Execution Time 0.049771785736083984 seconds
Json Execution Time 0.051209449768066406 seconds
Request Execution Time 0.9310669898986816 seconds
```

In the future, these results can be improved using Async SQL requests and proper NoSQL product indexer...

# Debug 
```
engine = create_engine('mysql+pymysql://root:******@127.0.0.1/magento2', echo=True)
```
If True, the Engine will log all statements and a repr() of their parameter lists to the default log handler, which defaults to sys.stdout for output. If set to the string "debug," result rows will also be printed to the standard output.

# "Introduction to SQLAlchemy 2020 (Tutorial)" by: Mike Bayer

https://www.youtube.com/watch?v=sO7FFPNvX2s

In this tutorial, we present a "from the ground up" tour of SQLAlchemy, what
the general idea of it is how it's organized and what it looks like to use
it.   This is the latest version of the "classic" SQLAlchemy tutorial  which
has been presented on many occasions since 2008, reworked for the current
recommended SQLAlchemy usage patterns with an emphasis on previewing the upcoming 1.4 and 2.0 releases of SQLAlchemy, which are poised to make major changes to many of SQLAlchemy's central paradigms and capabilities.
SQLAlchemy is presented in terms of a four-layered model, which include "Engine and Connection Basics", "Table Metadata", "SQL Expression Language", and "ORM Usage" which is broken into two sections and API use is presented in terms of a console runner application which participants can install locally and follow along.  The tutorial will also present some of the newest in-development features of SQLAlchemy 1.4 which have only just merged.
