"""Generate a realistic, deterministic e-commerce database for the agent to analyze.

The data belongs to a fictional outdoor-gear retailer, "Summit Supply Co." It has
deliberate patterns baked in (holiday peaks, summer camping season, year-over-year
growth, a poorly reviewed product) so there are interesting questions to ask.

Because we seed the random generator, every run produces the exact same database.
That matters for evals: the same question always has the same correct answer.
"""

from __future__ import annotations

import random
import sqlite3
from datetime import date, timedelta
from pathlib import Path

SCHEMA = """
CREATE TABLE customers (
    customer_id   INTEGER PRIMARY KEY,
    first_name    TEXT NOT NULL,
    last_name     TEXT NOT NULL,
    email         TEXT NOT NULL UNIQUE,
    country       TEXT NOT NULL,
    segment       TEXT NOT NULL CHECK (segment IN ('consumer', 'business')),
    signup_date   TEXT NOT NULL  -- ISO date, YYYY-MM-DD
);

CREATE TABLE products (
    product_id    INTEGER PRIMARY KEY,
    name          TEXT NOT NULL,
    category      TEXT NOT NULL,
    price         REAL NOT NULL,  -- current list price in USD
    cost          REAL NOT NULL   -- what it costs us to buy, in USD
);

CREATE TABLE orders (
    order_id      INTEGER PRIMARY KEY,
    customer_id   INTEGER NOT NULL REFERENCES customers(customer_id),
    order_date    TEXT NOT NULL,  -- ISO date, YYYY-MM-DD
    status        TEXT NOT NULL CHECK (status IN ('completed', 'shipped', 'cancelled', 'returned')),
    channel       TEXT NOT NULL CHECK (channel IN ('web', 'mobile', 'marketplace'))
);

CREATE TABLE order_items (
    order_item_id INTEGER PRIMARY KEY,
    order_id      INTEGER NOT NULL REFERENCES orders(order_id),
    product_id    INTEGER NOT NULL REFERENCES products(product_id),
    quantity      INTEGER NOT NULL CHECK (quantity > 0),
    unit_price    REAL NOT NULL   -- price actually paid per unit (after discounts)
);

CREATE TABLE reviews (
    review_id     INTEGER PRIMARY KEY,
    product_id    INTEGER NOT NULL REFERENCES products(product_id),
    customer_id   INTEGER NOT NULL REFERENCES customers(customer_id),
    rating        INTEGER NOT NULL CHECK (rating BETWEEN 1 AND 5),
    review_date   TEXT NOT NULL
);

CREATE INDEX idx_orders_customer ON orders(customer_id);
CREATE INDEX idx_orders_date ON orders(order_date);
CREATE INDEX idx_items_order ON order_items(order_id);
CREATE INDEX idx_items_product ON order_items(product_id);
CREATE INDEX idx_reviews_product ON reviews(product_id);
"""

# (name, list price). Cost is derived from a per-category margin below.
CATALOG: dict[str, list[tuple[str, float]]] = {
    "Footwear": [
        ("Ridgeline Trail Runner", 129.0),
        ("Summit Hiking Boot", 189.0),
        ("Canyon Approach Shoe", 149.0),
        ("Basecamp Slip-On", 69.0),
        ("Alpine Mountaineering Boot", 349.0),
        ("River Water Sandal", 59.0),
        ("Granite Trail Runner GTX", 159.0),
        ("Kids Explorer Boot", 79.0),
        ("Winter Snow Boot", 169.0),
        ("Ultralight Hiking Shoe", 139.0),
    ],
    "Apparel": [
        ("Storm Shell Rain Jacket", 199.0),
        ("Thermal Base Layer Top", 59.0),
        ("Fleece Quarter-Zip", 79.0),
        ("Down Puffer Jacket", 249.0),
        ("Convertible Hiking Pants", 89.0),
        ("Merino Wool Socks (3-pack)", 39.0),
        ("Sun Hoodie UPF 50", 65.0),
        ("Softshell Climbing Pants", 99.0),
        ("Insulated Winter Parka", 329.0),
        ("Trail Running Shorts", 45.0),
        ("Wool Beanie", 29.0),
        ("Windbreaker Vest", 69.0),
    ],
    "Camping": [
        ("Basecamp 4-Person Tent", 399.0),
        ("Ultralight 1-Person Tent", 329.0),
        ("Down Sleeping Bag 20F", 279.0),
        ("Synthetic Sleeping Bag 35F", 129.0),
        ("Self-Inflating Sleeping Pad", 99.0),
        ("Backpacking Stove", 59.0),
        ("Titanium Cookset", 79.0),
        ("Camp Chair", 49.0),
        ("Water Filter Pump", 89.0),
        ("LED Headlamp", 39.0),
        ("Hammock with Straps", 69.0),
        ("Cooler 45qt", 229.0),
    ],
    "Climbing": [
        ("Pro Climbing Harness", 79.0),
        ("Dynamic Rope 60m", 219.0),
        ("Locking Carabiner Set", 49.0),
        ("Climbing Helmet", 89.0),
        ("Bouldering Crash Pad", 199.0),
        ("Chalk Bag with Belt", 25.0),
        ("Belay Device", 35.0),
        ("Performance Climbing Shoe", 159.0),
    ],
    "Accessories": [
        ("40L Hiking Backpack", 179.0),
        ("Daypack 22L", 89.0),
        ("Trekking Poles (pair)", 119.0),
        ("Insulated Water Bottle", 35.0),
        ("Polarized Sunglasses", 79.0),
        ("GPS Watch", 299.0),
        ("Dry Bag 20L", 29.0),
        ("First Aid Kit", 45.0),
        ("Compass", 19.0),
        ("Bear Canister", 79.0),
    ],
}

# Fraction of the list price that we pay to our supplier.
COST_RATIO = {
    "Footwear": 0.55,
    "Apparel": 0.45,
    "Camping": 0.40,
    "Climbing": 0.50,
    "Accessories": 0.60,
}

# Products that will get systematically bad reviews (a story for the agent to find).
POORLY_REVIEWED = {"Ultralight 1-Person Tent"}

FIRST_NAMES = [
    "Olivia",
    "Liam",
    "Emma",
    "Noah",
    "Ava",
    "Elijah",
    "Sophia",
    "James",
    "Isabella",
    "Lucas",
    "Mia",
    "Mason",
    "Amelia",
    "Ethan",
    "Harper",
    "Logan",
    "Evelyn",
    "Aiden",
    "Abigail",
    "Jackson",
    "Priya",
    "Arjun",
    "Mei",
    "Hiroshi",
    "Fatima",
    "Omar",
    "Sofia",
    "Mateo",
    "Chloe",
    "Leo",
    "Zara",
    "Kai",
    "Nora",
    "Ravi",
    "Ingrid",
    "Lars",
    "Aisha",
    "Diego",
    "Hannah",
    "Felix",
]
LAST_NAMES = [
    "Smith",
    "Johnson",
    "Williams",
    "Brown",
    "Jones",
    "Garcia",
    "Miller",
    "Davis",
    "Rodriguez",
    "Martinez",
    "Patel",
    "Kim",
    "Nguyen",
    "Chen",
    "Singh",
    "Muller",
    "Schmidt",
    "Taylor",
    "Wilson",
    "Anderson",
    "Thomas",
    "Moore",
    "Martin",
    "Lee",
    "Walker",
    "Hall",
    "Young",
    "King",
    "Wright",
    "Lopez",
    "Hill",
    "Scott",
    "Green",
    "Adams",
    "Baker",
    "Nelson",
    "Carter",
    "Mitchell",
    "Perez",
]
COUNTRIES = [("USA", 0.50), ("Canada", 0.18), ("UK", 0.14), ("Germany", 0.10), ("Australia", 0.08)]

START = date(2024, 1, 1)
END = date(2025, 12, 31)

# Relative order volume per month: holiday peak in Nov/Dec, a bump in early summer.
MONTH_WEIGHT = {
    1: 0.8,
    2: 0.7,
    3: 0.85,
    4: 0.95,
    5: 1.1,
    6: 1.25,
    7: 1.2,
    8: 1.0,
    9: 0.9,
    10: 1.0,
    11: 1.5,
    12: 1.8,
}

DEFAULT_SEED = 42


def _weighted_choice(rng: random.Random, options: list[tuple[str, float]]) -> str:
    values, weights = zip(*options, strict=True)
    return rng.choices(values, weights=weights, k=1)[0]


def _random_date(rng: random.Random, start: date, end: date) -> date:
    return start + timedelta(days=rng.randint(0, (end - start).days))


def _daily_weights() -> list[tuple[date, float]]:
    """Weight every day in the range by seasonality and year-over-year growth."""
    days = []
    d = START
    while d <= END:
        growth = 1.0 if d.year == 2024 else 1.35  # the business grew ~35% in 2025
        days.append((d, MONTH_WEIGHT[d.month] * growth))
        d += timedelta(days=1)
    return days


def create_database(
    path: str | Path, seed: int = DEFAULT_SEED, n_customers: int = 600, n_orders: int = 5000
) -> Path:
    """Create (or overwrite) the SQLite database at `path`. Returns the path."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        path.unlink()

    rng = random.Random(seed)
    conn = sqlite3.connect(path)
    try:
        conn.executescript(SCHEMA)

        # --- products ---
        products = []  # (product_id, name, category, price, cost)
        pid = 1
        for category, items in CATALOG.items():
            for name, price in items:
                cost = round(price * COST_RATIO[category], 2)
                products.append((pid, name, category, price, cost))
                pid += 1
        conn.executemany("INSERT INTO products VALUES (?, ?, ?, ?, ?)", products)

        # --- customers ---
        customers = []
        for cid in range(1, n_customers + 1):
            first, last = rng.choice(FIRST_NAMES), rng.choice(LAST_NAMES)
            customers.append(
                (
                    cid,
                    first,
                    last,
                    f"{first.lower()}.{last.lower()}{cid}@example.com",
                    _weighted_choice(rng, COUNTRIES),
                    "business" if rng.random() < 0.15 else "consumer",
                    _random_date(
                        rng, START - timedelta(days=730), END - timedelta(days=60)
                    ).isoformat(),
                )
            )
        conn.executemany("INSERT INTO customers VALUES (?, ?, ?, ?, ?, ?, ?)", customers)

        # Some customers buy far more often than others (a long-tail distribution).
        # About 8% of customers never order at all.
        activity = [0.0 if rng.random() < 0.08 else rng.paretovariate(1.5) for _ in customers]

        # --- orders and order_items ---
        days, day_weights = zip(*_daily_weights(), strict=True)
        orders, items, item_id = [], [], 1
        for oid in range(1, n_orders + 1):
            order_date = rng.choices(days, weights=day_weights, k=1)[0]
            # Customers can't order before they sign up, so redraw until we find one who had.
            cust = rng.choices(customers, weights=activity, k=1)[0]
            while date.fromisoformat(cust[6]) > order_date:
                cust = rng.choices(customers, weights=activity, k=1)[0]

            # Mobile grows over time; marketplace stays flat.
            mobile_share = 0.20 if order_date.year == 2024 else 0.35
            channel = _weighted_choice(
                rng, [("web", 0.80 - mobile_share), ("mobile", mobile_share), ("marketplace", 0.20)]
            )
            recent = (END - order_date).days < 10
            status = _weighted_choice(
                rng,
                [
                    ("completed", 0.10 if recent else 0.86),
                    ("shipped", 0.80 if recent else 0.01),
                    ("cancelled", 0.05),
                    ("returned", 0.05 if not recent else 0.0),
                ],
            )
            orders.append((oid, cust[0], order_date.isoformat(), status, channel))

            for _ in range(rng.choices([1, 2, 3, 4], weights=[0.5, 0.3, 0.15, 0.05])[0]):
                product = rng.choice(products)
                # Camping sells better in summer; apparel sells better in winter.
                if (
                    product[2] == "Camping"
                    and order_date.month not in (5, 6, 7, 8)
                    and rng.random() < 0.4
                ):
                    product = rng.choice(products)
                if product[2] == "Apparel" and order_date.month in (6, 7, 8) and rng.random() < 0.4:
                    product = rng.choice(products)
                quantity = rng.choices([1, 2, 3], weights=[0.8, 0.15, 0.05])[0]
                discount = (
                    rng.choice([0, 0, 0, 0, 0.1, 0.15, 0.2])
                    if order_date.month in (11, 12)
                    else rng.choice([0, 0, 0, 0, 0, 0, 0.1])
                )
                unit_price = round(product[3] * (1 - discount), 2)
                items.append((item_id, oid, product[0], quantity, unit_price))
                item_id += 1
        conn.executemany("INSERT INTO orders VALUES (?, ?, ?, ?, ?)", orders)
        conn.executemany("INSERT INTO order_items VALUES (?, ?, ?, ?, ?)", items)

        # --- reviews: roughly 1 in 6 purchased items gets reviewed ---
        order_lookup = {o[0]: o for o in orders}
        product_lookup = {p[0]: p for p in products}
        reviews, rid = [], 1
        for _, order_id, product_id, _, _ in items:
            order = order_lookup[order_id]
            if order[3] not in ("completed", "returned") or rng.random() > 0.17:
                continue
            if product_lookup[product_id][1] in POORLY_REVIEWED or order[3] == "returned":
                rating = rng.choices([1, 2, 3, 4, 5], weights=[0.35, 0.30, 0.20, 0.10, 0.05])[0]
            else:
                rating = rng.choices([1, 2, 3, 4, 5], weights=[0.03, 0.05, 0.12, 0.35, 0.45])[0]
            review_date = date.fromisoformat(order[2]) + timedelta(days=rng.randint(3, 30))
            reviews.append((rid, product_id, order[1], rating, min(review_date, END).isoformat()))
            rid += 1
        conn.executemany("INSERT INTO reviews VALUES (?, ?, ?, ?, ?)", reviews)

        conn.commit()
    finally:
        conn.close()
    return path


if __name__ == "__main__":
    out = create_database("data/shop.db")
    print(f"Created {out}")
