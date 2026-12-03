"""Seed the database with synthetic e-commerce data. Safe to re-run (truncates first).

Planted story: the West region's sales drop sharply in the last full calendar month,
so questions like "Which region's sales dropped last month?" have a known answer.

Run from backend/:  python seed.py
"""
import random
from datetime import date, timedelta
from decimal import Decimal

from faker import Faker
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from app.config import ADMIN_DATABASE_URL
from app.models import Customer, Order, OrderItem, Product, Region

SEED = 42
N_CUSTOMERS = 500
DAYS = 365
REGIONS = ["North", "South", "East", "West", "Central"]
REGION_WEIGHT = {"North": 1.0, "South": 0.9, "East": 1.1, "West": 1.2, "Central": 0.7}
CATEGORIES = {
    "Electronics": (30, 900),
    "Clothing": (10, 120),
    "Home & Kitchen": (8, 250),
    "Books": (5, 40),
    "Sports": (12, 300),
    "Beauty": (6, 90),
}
PRODUCTS_PER_CATEGORY = 10
BASE_ORDERS_PER_DAY = 6  # per region at weight 1.0


def last_full_month(today: date) -> tuple[date, date]:
    end = today.replace(day=1) - timedelta(days=1)
    return end.replace(day=1), end


def main() -> None:
    random.seed(SEED)
    fake = Faker()
    Faker.seed(SEED)

    engine = create_engine(ADMIN_DATABASE_URL)
    today = date.today()
    start = today - timedelta(days=DAYS)
    drop_start, drop_end = last_full_month(today)

    with Session(engine) as s:
        s.execute(
            text(
                "TRUNCATE order_items, orders, products, customers, regions "
                "RESTART IDENTITY CASCADE"
            )
        )

        regions = [Region(name=n) for n in REGIONS]
        s.add_all(regions)
        s.flush()
        region_by_name = {r.name: r for r in regions}

        products = []
        for cat, (lo, hi) in CATEGORIES.items():
            for _ in range(PRODUCTS_PER_CATEGORY):
                price = Decimal(random.uniform(lo, hi)).quantize(Decimal("0.01"))
                cost = (price * Decimal(random.uniform(0.4, 0.75))).quantize(Decimal("0.01"))
                products.append(
                    Product(name=f"{fake.word().title()} {cat.split()[0]}", category=cat,
                            price=price, cost=cost)
                )
        s.add_all(products)

        customers_by_region: dict[str, list[Customer]] = {n: [] for n in REGIONS}
        weights = [REGION_WEIGHT[n] for n in REGIONS]
        for i in range(N_CUSTOMERS):
            name = random.choices(REGIONS, weights)[0]
            c = Customer(
                name=fake.name(),
                email=f"user{i}_{fake.user_name()}@example.com",
                region_id=region_by_name[name].id,
                signup_date=start - timedelta(days=random.randint(0, 400)),
            )
            customers_by_region[name].append(c)
        s.add_all([c for lst in customers_by_region.values() for c in lst])
        s.flush()

        n_orders = n_items = 0
        for offset in range(DAYS + 1):
            day = start + timedelta(days=offset)
            weekend = 1.25 if day.weekday() >= 5 else 1.0
            season = 1.4 if day.month in (11, 12) else 1.0
            for rname in REGIONS:
                factor = REGION_WEIGHT[rname] * weekend * season
                if rname == "West" and drop_start <= day <= drop_end:
                    factor *= 0.45  # the planted drop
                n = max(0, round(random.gauss(BASE_ORDERS_PER_DAY * factor, 1.5)))
                pool = customers_by_region[rname]
                if not pool:
                    continue
                for _ in range(n):
                    roll = random.random()
                    status = "completed" if roll < 0.90 else "cancelled" if roll < 0.96 else "returned"
                    order = Order(customer_id=random.choice(pool).id, order_date=day,
                                  status=status, total=Decimal("0"))
                    total = Decimal("0")
                    for p in random.sample(products, random.randint(1, 4)):
                        qty = random.randint(1, 3)
                        order.items.append(OrderItem(product_id=p.id, quantity=qty,
                                                     unit_price=p.price))
                        total += p.price * qty
                        n_items += 1
                    order.total = total
                    s.add(order)
                    n_orders += 1
            if offset % 30 == 0:
                s.flush()
        s.commit()

        print("Seed complete:")
        for t in ["regions", "customers", "products", "orders", "order_items"]:
            print(f"  {t:12} {s.execute(text(f'SELECT count(*) FROM {t}')).scalar()}")
        print(f"Planted drop: West, {drop_start} to {drop_end}")


if __name__ == "__main__":
    main()
