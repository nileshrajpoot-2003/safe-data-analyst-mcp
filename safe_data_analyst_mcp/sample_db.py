"""Builds a deterministic FAKE online-shop database for demos and tests. No real people or data."""
from __future__ import annotations

import random
import sqlite3
import sys
from datetime import date, timedelta
from pathlib import Path

FIRST = ["Asha", "Rohan", "Priya", "Aman", "Neha", "Vikram", "Sneha", "Arjun", "Isha", "Karan", "Meera", "Rahul",
         "Anita", "Dev", "Pooja", "Nikhil", "Kavya", "Sahil", "Divya", "Yash", "Tara", "Manav", "Riya", "Kabir"]
LAST = ["Sharma", "Verma", "Patel", "Singh", "Gupta", "Joshi", "Mehta", "Nair", "Reddy", "Khan", "Iyer", "Das",
        "Jain", "Rao", "Kapoor", "Bose", "Malhotra", "Chauhan", "Pillai", "Saxena"]
CITIES = ["Indore", "Bhopal", "Mumbai", "Delhi", "Bengaluru", "Pune", "Chennai", "Hyderabad", "Kolkata", "Jaipur"]
DOMAINS = ["gmail.com", "yahoo.com", "outlook.com", "example.org"]
CATALOG = {
    "Electronics": ["Wireless Earbuds", "Smart Watch", "Power Bank", "Bluetooth Speaker", "USB-C Hub", "Webcam",
                    "Mechanical Keyboard", "Gaming Mouse", "Phone Stand", "LED Desk Lamp"],
    "Home": ["Cotton Bedsheet", "Steel Water Bottle", "Ceramic Mug Set", "Wall Clock", "Storage Box", "Yoga Mat",
             "Table Fan", "Air Fryer", "Non-stick Pan", "Cushion Cover"],
    "Fashion": ["Denim Jacket", "Running Shoes", "Cotton T-Shirt", "Leather Wallet", "Sunglasses", "Backpack",
                "Wrist Band", "Cap", "Hoodie", "Formal Shirt"],
    "Books": ["Python Basics", "Data Science Handbook", "Machine Learning Guide", "Startup Playbook",
              "Mindful Habits", "SQL in Practice", "Cloud Computing 101", "AI Ethics", "Statistics Made Easy",
              "Design Thinking"],
    "Sports": ["Cricket Bat", "Football", "Dumbbell Set", "Badminton Racket", "Skipping Rope", "Resistance Bands",
               "Cycling Gloves", "Water Jug", "Tennis Balls", "Yoga Block"],
    "Grocery": ["Almonds 500g", "Green Tea", "Olive Oil 1L", "Peanut Butter", "Oats 1kg", "Dark Chocolate"],
}
STATUSES = [("delivered", 70), ("shipped", 10), ("cancelled", 8), ("returned", 7), ("pending", 5)]

SCHEMA = """
CREATE TABLE customers (
    id INTEGER PRIMARY KEY, name TEXT NOT NULL, email TEXT NOT NULL, phone TEXT NOT NULL,
    city TEXT NOT NULL, signup_date TEXT NOT NULL);
CREATE TABLE products (
    id INTEGER PRIMARY KEY, name TEXT NOT NULL, category TEXT NOT NULL, price REAL NOT NULL);
CREATE TABLE orders (
    id INTEGER PRIMARY KEY, customer_id INTEGER NOT NULL REFERENCES customers(id),
    order_date TEXT NOT NULL, status TEXT NOT NULL);
CREATE TABLE order_items (
    id INTEGER PRIMARY KEY, order_id INTEGER NOT NULL REFERENCES orders(id),
    product_id INTEGER NOT NULL REFERENCES products(id), quantity INTEGER NOT NULL, unit_price REAL NOT NULL);
CREATE TABLE employees (
    id INTEGER PRIMARY KEY, name TEXT NOT NULL, email TEXT NOT NULL, department TEXT NOT NULL, salary INTEGER NOT NULL);
CREATE INDEX idx_orders_customer ON orders(customer_id);
CREATE INDEX idx_orders_date ON orders(order_date);
CREATE INDEX idx_items_order ON order_items(order_id);
"""


def build(path: str | Path, seed: int = 42, customers: int = 500, orders: int = 3000) -> Path:
    """Create the database file (replacing any existing one) and return its path."""
    path = Path(path)
    if path.exists():
        path.unlink()
    rng = random.Random(seed)
    db = sqlite3.connect(path)
    db.executescript(SCHEMA)

    for cid in range(1, customers + 1):
        first, last = rng.choice(FIRST), rng.choice(LAST)
        email = f"{first}.{last}{cid}@{rng.choice(DOMAINS)}".lower()
        phone = "+91" + "".join(str(rng.randint(0, 9)) for _ in range(10))
        signup = date(2025, 1, 1) + timedelta(days=rng.randint(0, 540))
        db.execute("INSERT INTO customers VALUES (?,?,?,?,?,?)",
                   (cid, f"{first} {last}", email, phone, rng.choice(CITIES), signup.isoformat()))

    pid, prices = 0, {}
    for category, names in CATALOG.items():
        for name in names:
            pid += 1
            prices[pid] = round(rng.uniform(5, 150) * (3 if category == "Electronics" else 1), 2)
            db.execute("INSERT INTO products VALUES (?,?,?,?)", (pid, name, category, prices[pid]))

    status_pool = [s for s, weight in STATUSES for _ in range(weight)]
    start = date(2025, 7, 1)
    span = (date(2026, 12, 20) - start).days
    item_id = 0
    for oid in range(1, orders + 1):
        order_date = start + timedelta(days=rng.randint(0, span))
        db.execute("INSERT INTO orders VALUES (?,?,?,?)",
                   (oid, rng.randint(1, customers), order_date.isoformat(), rng.choice(status_pool)))
        for product in rng.sample(range(1, pid + 1), rng.randint(1, 4)):
            item_id += 1
            db.execute("INSERT INTO order_items VALUES (?,?,?,?,?)",
                       (item_id, oid, product, rng.randint(1, 3), prices[product]))

    for eid, (name, dept) in enumerate([("Alok Menon", "Engineering"), ("Sunita Rao", "Finance"),
                                        ("Imran Qureshi", "Support"), ("Lata Desai", "Marketing")], start=1):
        db.execute("INSERT INTO employees VALUES (?,?,?,?,?)",
                   (eid, name, f"{name.split()[0].lower()}@shop.example", dept, rng.randint(40, 140) * 1000))
    db.commit()
    db.close()
    return path


if __name__ == "__main__":
    target = sys.argv[1] if len(sys.argv) > 1 else "shop.db"
    print(f"Created {build(target)} (fake data, seed 42)")
