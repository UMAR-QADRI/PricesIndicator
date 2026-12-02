from __future__ import annotations

import hashlib
import logging

from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from database import AsyncSessionLocal
from models import Product, ProductPriceHistory, ProductReview, SearchCoverage
from relevance import is_relevant, normalize_query, query_tokens
from scraper_timeouts import empty_result_ttl_seconds, search_coverage_ttl_seconds

logger = logging.getLogger("prices_indicator.products")

MAX_DB_CANDIDATES = 200


def _reviews_to_response(reviews: list[ProductReview]) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for review in reviews:
        item: dict[str, Any] = {
            "author": review.author,
            "rating": float(review.rating) if review.rating is not None else None,
            "title": review.title,
            "text": review.text,
            "date": review.date,
            "images": review.images or [],
        }
        if review.source_review:
            item["source"] = review.source_review
        result.append(item)
    return result


def product_to_response(product: Product) -> dict[str, Any]:
    response: dict[str, Any] = {
        "title": product.product_name,
        "name": product.product_name,
        "product_name": product.product_name,
        "normalized_product_name": product.normalized_product_name,
        "price": float(product.current_price) if product.current_price is not None else None,
        "current_price": float(product.current_price) if product.current_price is not None else None,
        "original_price": float(product.original_price) if product.original_price is not None else None,
        "discount_percentage": (
            float(product.discount_percentage)
            if product.discount_percentage is not None
            else None
        ),
        "currency": product.currency,
        "brand": product.brand,
        "model": product.model,
        "category": product.category,
        "variant": product.variant,
        "specifications": product.specifications,
        "description": product.description,
        "platform": product.marketplace_name,
        "marketplace_name": product.marketplace_name,
        "scraper_name": product.scraper_name,
        "seller": product.seller_name,
        "seller_name": product.seller_name,
        "product_url": product.product_url,
        "image": product.product_image,
        "images": product.additional_images or [],
        "availability": product.availability,
        "stock_status": product.stock_status,
        "rating": float(product.rating) if product.rating is not None else None,
        "review_count": product.review_count,
        "reviews": _reviews_to_response(product.reviews),
        "price_timestamp": product.price_timestamp.isoformat() if product.price_timestamp else None,
        "last_fetched_at": product.last_fetched_at.isoformat() if product.last_fetched_at else None,
        "updated_at": product.updated_at.isoformat() if product.updated_at else None,
        "source": "database",
    }
    if product.attributes:
        response.update(product.attributes)
    if response.get("discount_percentage") is not None:
        response["discount"] = f"{response['discount_percentage']}%"
    return response


async def upsert_products(
    session: AsyncSession,
    normalized_products: list[dict[str, Any]],
) -> int:
    saved = 0

    for item in normalized_products:
        identity_key = item.get("identity_key")
        if not identity_key or not item.get("product_name"):
            continue

        result = await session.execute(
            select(Product).where(Product.identity_key == identity_key)
        )
        product = result.scalar_one_or_none()

        if product is None:
            product = Product(identity_key=identity_key)
            session.add(product)
            new_price = True
        else:
            new_price = (
                product.current_price != item["current_price"]
                or product.original_price != item["original_price"]
                or product.currency != item["currency"]
            )

        now = datetime.now(timezone.utc)
        product.product_name = item["product_name"]
        product.normalized_product_name = item["normalized_product_name"] or ""
        product.brand = item["brand"]
        product.model = item["model"]
        product.category = item["category"]
        product.variant = item["variant"]
        product.specifications = item["specifications"]
        product.description = item["description"]
        product.attributes = item["attributes"]
        product.current_price = item["current_price"]
        product.original_price = item["original_price"]
        product.discount_percentage = item["discount_percentage"]
        product.currency = item["currency"]
        product.price_timestamp = item["price_timestamp"]
        product.marketplace_name = item["marketplace_name"]
        product.seller_name = item["seller_name"]
        product.product_url = item["product_url"]
        product.marketplace_product_id = item["marketplace_product_id"]
        product.product_image = item["product_image"]
        product.additional_images = item["additional_images"]
        product.availability = item["availability"]
        product.stock_status = item["stock_status"]
        product.rating = item["rating"]
        product.review_count = item["review_count"]
        product.search_keyword = item["search_keyword"]
        product.scraper_name = item["scraper_name"]
        product.search_tokens = item["search_tokens"]
        product.last_fetched_at = now

        await session.flush()

        await session.execute(
            delete(ProductReview).where(ProductReview.product_id == product.id)
        )
        for review in item["reviews"]:
            session.add(
                ProductReview(
                    product_id=product.id,
                    author=review["author"],
                    rating=review["rating"],
                    title=review["title"],
                    text=review["text"],
                    date=review["date"],
                    images=review["images"],
                    source_review=review["source"],
                )
            )

        if new_price:
            session.add(
                ProductPriceHistory(
                    product_id=product.id,
                    current_price=item["current_price"],
                    original_price=item["original_price"],
                    currency=item["currency"],
                    observed_at=now,
                )
            )
        saved += 1

    await session.commit()
    return saved


async def _verify_product_saved(identity_key: str) -> bool:
    async with AsyncSessionLocal() as session:
        result = await session.execute(
            select(Product.id).where(Product.identity_key == identity_key)
        )
        return result.scalar_one_or_none() is not None


async def save_normalized_products(
    products: list[dict[str, Any]],
) -> dict[str, Any]:
    saved: list[str] = []
    failed: list[dict[str, Any]] = []

    for item in products:
        identity_key = item.get("identity_key")
        title = item.get("product_name") or item.get("title") or "Untitled product"

        if not identity_key:
            failed.append(
                {
                    "title": title,
                    "identity_key": None,
                    "error": "Product has no stable identity key.",
                }
            )
            continue

        try:
            async with AsyncSessionLocal() as session:
                count = await upsert_products(session, [item])
                if count != 1:
                    raise RuntimeError("Upsert did not save the product.")

            if not await _verify_product_saved(identity_key):
                raise RuntimeError("Committed product could not be verified.")

            saved.append(identity_key)
        except Exception as exc:
            logger.exception("Unable to persist product %s", title)
            failed.append(
                {
                    "title": title,
                    "identity_key": identity_key,
                    "error": f"{type(exc).__name__}: {exc}",
                }
            )

    return {
        "saved": len(saved),
        "verified": len(saved),
        "failed": failed,
        "identities": saved,
    }


async def search_relevant_products(
    session: AsyncSession,
    keyword: str,
    scraper_ids: list[str],
    limit: int,
) -> dict[str, list[dict[str, Any]]]:
    tokens = query_tokens(keyword)
    if not tokens or not scraper_ids:
        return {}

    result = await session.execute(
        select(Product)
        .options(selectinload(Product.reviews))
        .where(
            Product.scraper_name.in_(scraper_ids),
            Product.search_tokens.overlap(tokens),
        )
        .order_by(Product.last_fetched_at.desc())
        .limit(MAX_DB_CANDIDATES)
    )
    products = result.scalars().all()

    grouped: dict[str, list[dict[str, Any]]] = {}
    for product in products:
        if not is_relevant(tokens, product_to_response(product)):
            continue
        scraper_id = product.scraper_name
        if not scraper_id or len(grouped.get(scraper_id, [])) >= limit:
            continue
        grouped.setdefault(scraper_id, []).append(product_to_response(product))

    return grouped


def coverage_identity(keyword: str, category: str, scraper_id: str) -> str:
    del category
    raw = f"{normalize_query(keyword)}|{scraper_id.strip().lower()}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def coverage_is_fresh(record: SearchCoverage | None, now: datetime | None = None) -> bool:
    if record is None or record.fresh_until is None:
        return False
    if record.status not in {"success", "empty", "partial"}:
        return False
    fresh_until = record.fresh_until
    if fresh_until.tzinfo is None:
        fresh_until = fresh_until.replace(tzinfo=timezone.utc)
    current = now or datetime.now(timezone.utc)
    return fresh_until > current


async def get_search_coverage(
    session: AsyncSession,
    keyword: str,
    category: str,
    scraper_ids: list[str],
) -> dict[str, SearchCoverage]:
    if not scraper_ids:
        return {}
    identities = [coverage_identity(keyword, category, scraper_id) for scraper_id in scraper_ids]
    result = await session.execute(
        select(SearchCoverage).where(SearchCoverage.identity_key.in_(identities))
    )
    return {record.identity_key: record for record in result.scalars().all()}


async def record_search_coverage(
    session: AsyncSession,
    keyword: str,
    category: str,
    statuses: dict[str, str],
    result_counts: dict[str, int],
    cache_days: dict[str, int] | None = None,
) -> None:
    now = datetime.now(timezone.utc)
    for scraper_id, status in statuses.items():
        identity = coverage_identity(keyword, category, scraper_id)
        result = await session.execute(
            select(SearchCoverage).where(SearchCoverage.identity_key == identity)
        )
        record = result.scalar_one_or_none()
        if record is None:
            record = SearchCoverage(
                identity_key=identity,
                search_keyword=keyword,
                category=category,
                scraper_name=scraper_id,
                status=status,
            )
            session.add(record)

        record.status = status
        record.product_count = max(0, int(result_counts.get(scraper_id, 0)))
        record.search_keyword = keyword
        record.category = category

        configured_days = (cache_days or {}).get(scraper_id)
        if status in {"success", "partial"}:
            record.last_success_at = now
            ttl_seconds = (
                max(1, int(configured_days)) * 86400
                if configured_days is not None
                else search_coverage_ttl_seconds()
            )
            record.fresh_until = now + timedelta(seconds=ttl_seconds)
        elif status == "empty":
            record.last_empty_at = now
            ttl_seconds = (
                max(1, int(configured_days)) * 86400
                if configured_days is not None
                else empty_result_ttl_seconds()
            )
            record.fresh_until = now + timedelta(seconds=ttl_seconds)
        else:
            record.last_failed_at = now
            record.fresh_until = None

    await session.commit()
