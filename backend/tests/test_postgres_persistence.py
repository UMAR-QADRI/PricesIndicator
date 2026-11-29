import uuid

import pytest
from sqlalchemy import delete, func, select

from database import AsyncSessionLocal
from models import Product, ProductPriceHistory, ProductReview
from product_normalizer import normalize_product
from product_repository import save_normalized_products


def _normalized_product(token: str, price: str) -> dict:
    return normalize_product(
        {
            "title": f"Pytest Persistence Verification Chips {token}",
            "brand": "Pytest",
            "price": f"PKR {price}",
            "original_price": "PKR 500",
            "product_url": f"https://example.invalid/pytest/{token}",
            "reviews": [
                {
                    "author": "Persistence Tester",
                    "rating": 5,
                    "text": "Stored review text",
                    "images": [{"url": "//cdn.example.invalid/pytest-image.jpg"}],
                }
            ],
        },
        "pytest",
        "Pytest Store",
        "pytest persistence verification",
    )


async def _counts(session, identity_key):
    product_result = await session.execute(
        select(
            func.count(),
            Product.marketplace_name,
            Product.product_url,
            Product.current_price,
            Product.search_keyword,
            Product.last_fetched_at,
            Product.created_at,
        )
        .where(Product.identity_key == identity_key)
        .group_by(
            Product.marketplace_name,
            Product.product_url,
            Product.current_price,
            Product.search_keyword,
            Product.last_fetched_at,
            Product.created_at,
        )
    )
    product_row = product_result.first()

    review_count = await session.execute(
        select(func.count())
        .select_from(ProductReview)
        .join(Product, Product.id == ProductReview.product_id)
        .where(Product.identity_key == identity_key)
    )
    history_count = await session.execute(
        select(func.count())
        .select_from(ProductPriceHistory)
        .join(Product, Product.id == ProductPriceHistory.product_id)
        .where(Product.identity_key == identity_key)
    )
    return product_row, review_count.scalar_one(), history_count.scalar_one()


@pytest.mark.asyncio
async def test_actual_postgres_persistence_duplicate_and_price_history():
    token = uuid.uuid4().hex[:12]
    first = _normalized_product(token, "350")
    identity_key = first["identity_key"]

    async with AsyncSessionLocal() as session:
        users_before = await session.execute(select(func.count()).select_from(Product.__table__.metadata.tables["users"]))

    try:
        first_save = await save_normalized_products([first])
        assert first_save["saved"] == 1
        assert first_save["verified"] == 1
        assert first_save["failed"] == []

        async with AsyncSessionLocal() as session:
            row, reviews, history = await _counts(session, identity_key)
            assert row is not None
            assert row.marketplace_name == "Pytest Store"
            assert row.product_url.endswith(token)
            assert float(row.current_price) == 350.0
            assert row.search_keyword == "pytest persistence verification"
            assert row.last_fetched_at is not None
            assert row.created_at is not None
            assert reviews == 1
            assert history == 1

            review_row = await session.execute(
                select(ProductReview.images)
                .join(Product, Product.id == ProductReview.product_id)
                .where(Product.identity_key == identity_key)
            )
            assert review_row.scalar_one() == [
                "https://cdn.example.invalid/pytest-image.jpg"
            ]

        second_save = await save_normalized_products([first])
        assert second_save["saved"] == 1

        async with AsyncSessionLocal() as session:
            rows, _, history = await _counts(session, identity_key)
            assert rows is not None
            assert history == 1

        changed = _normalized_product(token, "420")
        assert changed["identity_key"] == identity_key
        changed_save = await save_normalized_products([changed])
        assert changed_save["saved"] == 1

        async with AsyncSessionLocal() as session:
            row, _, history = await _counts(session, identity_key)
            assert float(row.current_price) == 420.0
            assert history == 2

            users_after = await session.execute(
                select(func.count()).select_from(Product.__table__.metadata.tables["users"])
            )
            assert users_after.scalar_one() == users_before.scalar_one()
    finally:
        async with AsyncSessionLocal() as session:
            product_id_result = await session.execute(
                select(Product.id).where(Product.identity_key == identity_key)
            )
            product_id = product_id_result.scalar_one_or_none()
            if product_id is not None:
                await session.execute(
                    delete(ProductReview).where(ProductReview.product_id == product_id)
                )
                await session.execute(
                    delete(ProductPriceHistory).where(
                        ProductPriceHistory.product_id == product_id
                    )
                )
                await session.execute(delete(Product).where(Product.id == product_id))
                await session.commit()
