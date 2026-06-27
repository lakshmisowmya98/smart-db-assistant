"""Create a sample SQLite database (example.db) with realistic data so you can
test every part of the dashboard: filtered SELECTs, JOINs, aggregations, LIMIT
enforcement, and the destructive-op impact analysis (real foreign-key chains).

Run:  python seed_example.py
Then connect in the UI with:  sqlite:///./example.db

Schema (foreign keys chain so DROP/DELETE impact analysis has dependents):
    categories ─< products ─< order_items >─ orders >─ customers
"""
import random
import sqlite3
from datetime import date, timedelta

random.seed(42)  # deterministic data every run

con = sqlite3.connect("example.db")
cur = con.cursor()

cur.executescript(
    """
    DROP TABLE IF EXISTS order_items;
    DROP TABLE IF EXISTS orders;
    DROP TABLE IF EXISTS products;
    DROP TABLE IF EXISTS categories;
    DROP TABLE IF EXISTS customers;

    CREATE TABLE categories (
        id   INTEGER PRIMARY KEY,
        name TEXT NOT NULL
    );

    CREATE TABLE products (
        id          INTEGER PRIMARY KEY,
        name        TEXT NOT NULL,
        category_id INTEGER NOT NULL REFERENCES categories(id),
        price       NUMERIC NOT NULL,
        stock       INTEGER NOT NULL
    );

    CREATE TABLE customers (
        id         INTEGER PRIMARY KEY,
        name       TEXT NOT NULL,
        email      TEXT NOT NULL,
        country    TEXT NOT NULL,
        created_at TEXT NOT NULL
    );

    CREATE TABLE orders (
        id          INTEGER PRIMARY KEY,
        customer_id INTEGER NOT NULL REFERENCES customers(id),
        status      TEXT NOT NULL,
        total       NUMERIC NOT NULL,
        created_at  TEXT NOT NULL
    );

    CREATE TABLE order_items (
        id         INTEGER PRIMARY KEY,
        order_id   INTEGER NOT NULL REFERENCES orders(id),
        product_id INTEGER NOT NULL REFERENCES products(id),
        qty        INTEGER NOT NULL,
        unit_price NUMERIC NOT NULL
    );
    """
)

# ---- categories ----
category_names = ["Electronics", "Books", "Home", "Toys", "Clothing", "Sports", "Garden", "Office"]
categories = list(enumerate(category_names, start=1))
cur.executemany("INSERT INTO categories VALUES (?,?)", categories)

# ---- products ----
adjectives = ["Pro", "Mini", "Max", "Lite", "Ultra", "Eco", "Smart", "Classic"]
nouns = ["Widget", "Gadget", "Sprocket", "Gizmo", "Device", "Tool", "Kit", "Pack"]
products = []
for pid in range(1, 41):
    name = f"{random.choice(adjectives)} {random.choice(nouns)}"
    category_id = random.randint(1, len(categories))
    price = round(random.uniform(5, 500), 2)
    stock = random.randint(0, 200)
    products.append((pid, name, category_id, price, stock))
cur.executemany("INSERT INTO products VALUES (?,?,?,?,?)", products)

# ---- customers ----
first = ["Alice", "Bob", "Chitra", "Diego", "Emma", "Farid", "Gita", "Hiro",
         "Ivan", "Jaya", "Kabir", "Lena", "Mei", "Noor", "Omar", "Priya",
         "Quinn", "Ravi", "Sara", "Tom", "Uma", "Vik", "Wei", "Xena", "Yusuf", "Zoe"]
countries = ["US", "UK", "IN", "MX", "DE", "CA", "AU", "JP", "BR", "FR"]
customers = []
base = date(2023, 1, 1)
for cid in range(1, 41):
    name = f"{random.choice(first)} {chr(random.randint(65, 90))}."
    email = f"user{cid}@example.com"
    country = random.choice(countries)
    created = (base + timedelta(days=random.randint(0, 700))).isoformat()
    customers.append((cid, name, email, country, created))
cur.executemany("INSERT INTO customers VALUES (?,?,?,?,?)", customers)

# ---- orders + order_items (totals computed from items) ----
statuses = ["paid", "paid", "paid", "pending", "refunded", "cancelled"]  # weighted toward paid
product_prices = {p[0]: p[3] for p in products}
orders = []
order_items = []
item_id = 1
for oid in range(1, 161):  # 160 orders
    customer_id = random.randint(1, len(customers))
    status = random.choice(statuses)
    created = (base + timedelta(days=random.randint(0, 850))).isoformat()
    n_items = random.randint(1, 5)
    total = 0.0
    for _ in range(n_items):
        product_id = random.randint(1, len(products))
        qty = random.randint(1, 4)
        unit_price = product_prices[product_id]
        order_items.append((item_id, oid, product_id, qty, unit_price))
        total += qty * unit_price
        item_id += 1
    orders.append((oid, customer_id, status, round(total, 2), created))

cur.executemany("INSERT INTO orders VALUES (?,?,?,?,?)", orders)
cur.executemany("INSERT INTO order_items VALUES (?,?,?,?,?)", order_items)

con.commit()

# ---- report ----
def count(table):
    return cur.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]

print("Created example.db:")
for t in ["categories", "products", "customers", "orders", "order_items"]:
    print(f"  {t:12} {count(t):>4} rows")
con.close()
