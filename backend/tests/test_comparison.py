from types import SimpleNamespace
from uuid import uuid4

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker

import main
from comparison import amount, compare_results
from database import engine
from models import Product, ProductPriceHistory, ProductReview
from product_repository import product_to_response

QUERY = "Samsung Galaxy S25 Ultra 256GB"


def test_exact_group():
    results = {
        "a": [{"title": QUERY}, {"title": QUERY, "color": "Blue"}],
        "b": [
            {"title": "Galaxy S25-Ultra 256 GB", "brand": "Samsung"},
            {"title": QUERY, "ram": "12GB"},
        ],
    }
    groups = compare_results(QUERY, results)
    assert sorted(map(len, groups.values())) == [1, 1, 2]
    assert results["a"][0]["equivalence_group"] == results["b"][0]["equivalence_group"]


@pytest.mark.parametrize(
    "item",
    [
        {"title": QUERY.replace("Ultra", "Plus")},
        {"title": QUERY.replace("25", "24")},
        {"title": QUERY.replace("256", "512")},
        {"title": QUERY + " cover"},
        {"title": QUERY, "specifications": {"Storage": "512GB"}},
        {"title": QUERY, "model": "S24"},
        {"title": QUERY, "brand": "Apple"},
        {"title": QUERY, "variant": "unknown"},
    ],
)
def test_mismatches(item):
    assert not compare_results(QUERY, {"a": [item]})


@pytest.mark.parametrize("price", [0, -1, None, "call", "NaN", "USD 30", "10-20"])
def test_invalid_prices(price):
    assert amount({"price": price, "currency": "PKR"}) is None


@pytest.mark.asyncio
async def test_admin_and_stored_results(monkeypatch):
    await engine.dispose()
    async with engine.connect() as conn:
        tx = await conn.begin()
        factory = async_sessionmaker(
            conn, expire_on_commit=False, join_transaction_mode="create_savepoint"
        )

        async def session():
            async with factory() as db:
                yield db

        monkeypatch.setitem(main.app.dependency_overrides, main.get_db, session)
        try:
            async with factory() as db:
                token = uuid4().hex
                for store, price in zip(
                    ("a", "a", "b", "c", "d"),
                    (310000, 310000, 305000, 315000, 299000),
                    strict=True,
                ):
                    db.add(
                        Product(
                            product_name=QUERY,
                            scraper_name=token + store,
                            marketplace_name=store,
                            currency="PKR",
                            current_price=price,
                            product_url="https://example.org/" + store,
                        )
                    )
                await db.flush()
                ids = list(
                    await db.scalars(
                        select(Product.id)
                        .where(Product.scraper_name.startswith(token))
                        .order_by(Product.id)
                    )
                )
                db.add(ProductReview(product_id=ids[0], text="test"))
                db.add(
                    ProductPriceHistory(
                        product_id=ids[0], current_price=310000, currency="PKR"
                    )
                )
                await db.commit()
                rows = await db.scalars(
                    select(Product).where(Product.id.in_(ids)).order_by(Product.id)
                )
                results = {}
                for row in rows:
                    await db.refresh(row, ["reviews", "price_history"])
                    results.setdefault(row.marketplace_name, []).append(
                        product_to_response(row)
                    )
                assert len(compare_results(QUERY, results)) == 1
                assert sorted(
                    {p["comparison_price"] for items in results.values() for p in items}
                )[:3] == [299000, 305000, 310000]
            url = "/api/admin/listings"
            target = f"{url}/{ids[0]}"
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=main.app), base_url="http://test"
            ) as client:
                assert (await client.get(url)).status_code == 401
                assert (await client.delete(target)).status_code == 401
                user = SimpleNamespace(role="user")
                monkeypatch.setitem(
                    main.app.dependency_overrides, main.get_current_user, lambda: user
                )
                assert (await client.get(url)).status_code == 403
                assert (await client.delete(target)).status_code == 403
                user.role = "admin"
                assert (await client.delete(url + "/0")).status_code == 422
                page = await client.get(
                    url, params={"title": "ultra", "source": token + "a"}
                )
                assert len(page.json()["items"]) == 2
                assert "Possible duplicate" in page.json()["items"][0]["issues"]
                assert (await client.delete(target)).status_code == 204
                assert (await client.delete(target)).status_code == 404
                assert set(
                    await conn.scalars(select(Product.id).where(Product.id.in_(ids)))
                ) == set(ids[1:])
                for model in (ProductReview, ProductPriceHistory):
                    assert (
                        await conn.scalar(
                            select(model.id).where(model.product_id == ids[0])
                        )
                        is None
                    )
        finally:
            await tx.rollback()
    await engine.dispose()


def test_structured_capacity_and_ram():
    matches = {
        "a": [{"title": "Samsung Galaxy S25 Ultra", "storage": "256 GB"}],
        "b": [{"title": "Galaxy S25 Ultra 256GB"}],
    }
    assert len(next(iter(compare_results(QUERY, matches).values()))) == 2
    query = "Samsung Galaxy A07 6GB+128GB"
    assert compare_results(query, {"a": [{"title": query}]})
    assert not compare_results(query, {"a": [{"title": query, "ram": "8GB"}]})
    assert not compare_results(
        "Samsung Galaxy S25", {"a": [{"title": "Samsung Galaxy S25"}]}
    )


@pytest.mark.parametrize(
    ("query", "titles", "rejected"),
    [
        (
            "iPhone 17 Pro Max",
            [
                "Apple iPhone 17 Pro Max",
                "iPhone 17 Pro Max 256GB",
                "Apple iPhone 17 Pro Max 512GB",
                "iPhone 17 Pro Max 1TB",
                "Apple iPhone 17 Pro Max PTA Approved",
                "APPLE iPhone-17  Pro Max 256 GB",
            ],
            [
                "iPhone 17",
                "iPhone 17 Pro",
                "iPhone 17 Plus",
                "iPhone 16 Pro Max",
                "Samsung Galaxy S25 Ultra",
                "Case for iPhone 17 Pro Max",
            ],
        ),
        (
            "Samsung Galaxy S25 Ultra",
            ["Samsung Galaxy S25 Ultra 256GB", "Samsung Galaxy S25 Ultra 1TB"],
            ["Samsung Galaxy S25 Plus", "Samsung Galaxy S24 Ultra"],
        ),
        (
            "Redmi Note 14",
            ["Xiaomi Redmi Note 14 8GB+128GB", "Redmi Note 14 5G Blue"],
            ["Redmi Note 14 Pro", "Redmi Note 13", "Redmi Note 140"],
        ),
        (
            "HP Laptop",
            ["HP Victus Gaming Laptop", "Laptop HP EliteBook 16GB"],
            [
                "Dell Laptop",
                "HP Laptop Charger",
                "HP Printer",
                "HP Docking Station for HP Laptop",
            ],
        ),
    ],
)
def test_keyword_discovery(query, titles, rejected):
    results = {
        str(i): [{"title": title, "price": 100, "currency": "PKR"}]
        for i, title in enumerate(titles + rejected)
    }
    compare_results(query, results)
    assert [row[0]["keyword_match"] for row in results.values()] == [True] * len(
        titles
    ) + [False] * len(rejected)


def test_keyword_is_independent_of_exact_group():
    query = "iPhone 17 Pro Max"
    item = {
        "title": query,
        "color": "Blue",
        "specifications": {"RAM": "8GB", "PTA Status": "Approved"},
    }
    results = {"a": [item]}
    assert compare_results(query, results) == {}
    assert item["keyword_match"]
    assert all(
        value in item["variant_details"] for value in ["Blue", "8GB", "Approved"]
    )
    compare_results(query + " 256GB", results)
    assert not item["keyword_match"]
