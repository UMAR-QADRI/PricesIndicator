from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from models import Product
from product_normalizer import normalize_product
from product_repository import search_relevant_products, upsert_products


def make_product(**overrides):
    values = {
        "scraper_name": "daraz",
        "product_name": "Lay's Classic Chips",
        "normalized_product_name": "lays classic chips",
        "search_tokens": ["lays", "classic", "chips"],
        "last_fetched_at": datetime.now(timezone.utc),
    }
    values.update(overrides)
    product = Product(**values)
    product.reviews = []
    return product


class FakeResult:
    def __init__(self, products=None, one=None):
        self._products = products or []
        self._one = one

    def scalars(self):
        return self

    def all(self):
        return self._products

    def scalar_one_or_none(self):
        return self._one


class FakeSession:
    def __init__(self, products=None):
        self.products = products or []
        self.added = []
        self.commits = 0

    async def execute(self, statement):
        return FakeResult(products=self.products)

    async def flush(self):
        return None

    def add(self, item):
        self.added.append(item)

    async def commit(self):
        self.commits += 1


@pytest.mark.asyncio
async def test_database_search_returns_relevant_products():
    session = FakeSession(
        [
            make_product(),
            make_product(
                product_name="iPhone 17 Pro Max",
                normalized_product_name="iphone 17 pro max",
                search_tokens=["iphone", "17", "pro", "max"],
            ),
        ]
    )

    results = await search_relevant_products(session, "Lays", ["daraz"], 10)

    assert [item["title"] for item in results["daraz"]] == ["Lay's Classic Chips"]


@pytest.mark.asyncio
async def test_irrelevant_database_results_are_rejected():
    session = FakeSession(
        [
            make_product(
                product_name="iPhone 17 Pro Max",
                normalized_product_name="iphone 17 pro max",
                search_tokens=["iphone", "17", "pro", "max"],
            )
        ]
    )

    results = await search_relevant_products(session, "Lays", ["daraz"], 10)

    assert results == {}


@pytest.mark.asyncio
async def test_duplicate_products_are_updated_and_variants_stay_separate():
    base = {
        "title": "Apple iPhone 17 Pro Max 256GB",
        "brand": "Apple",
        "product_url": "https://example.com/iphone-256",
        "price": "PKR 399,999",
        "seller": "Store",
    }
    variant = dict(base, title="Apple iPhone 17 Pro Max 512GB", product_url="https://example.com/iphone-512")
    first = normalize_product(base, "daraz", "Daraz", "iPhone 17 Pro Max")
    second = normalize_product(variant, "daraz", "Daraz", "iPhone 17 Pro Max")
    existing = Product(identity_key=first["identity_key"], product_name=first["product_name"])
    session = FakeSession()
    session.execute = lambda statement: SimpleNamespace(
        scalar_one_or_none=lambda: existing if statement is not None else None
    )
    # The fake above always returns the same row; simulate a new variant on the third call.
    calls = {"count": 0}

    async def execute(statement):
        calls["count"] += 1
        one = None
        if calls["count"] <= 2:
            one = existing
        return FakeResult(one=one)

    session.execute = execute

    saved = await upsert_products(session, [first, second])

    assert saved == 2
    assert session.commits == 1
    assert any(
        isinstance(item, Product) and item.identity_key == second["identity_key"]
        for item in session.added
    )
    assert existing.product_name == first["product_name"]
