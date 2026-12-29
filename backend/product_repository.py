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


def _price_history_to_response(entries: list[ProductPriceHistory]) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for entry in entries:
        old_price = entry.old_price if entry.old_price is not None else entry.original_price
        new_price = entry.new_price if entry.new_price is not None else entry.current_price
        items.append(
            {
                "old_price": float(old_price) if old_price is not None else None,
                "new_price": float(new_price) if new_price is not None else None,
                "currency": entry.currency,
                "scraper_name": entry.scraper_name,
                "recorded_at": (entry.recorded_at or entry.observed_at).isoformat()
                if (entry.recorded_at or entry.observed_at)
                else None,
            }
        )
    return items


def product_to_response(product: Product) -> dict[str, Any]:
    history_entries = sorted(
        list(getattr(product, "price_history", []) or []),
        key=lambda item: item.recorded_at or item.observed_at or datetime.min.replace(tzinfo=timezone.utc),
        reverse=True,
    )[:20]
    previous_price = (
        float(product.previous_price) if product.previous_price is not None else None
    )
    current_price = float(product.current_price) if product.current_price is not None else None
    price_change = None
    price_change_percent = None
    if previous_price is not None and current_price is not None:
        price_change = round(current_price - previous_price, 2)
        if previous_price != 0:
            price_change_percent = round((price_change / previous_price) * 100, 2)

    response: dict[str, Any] = {
        "id": product.id,
        "identity_key": product.identity_key,
        "title": product.product_name,
        "name": product.product_name,
        "product_name": product.product_name,
        "normalized_product_name": product.normalized_product_name,
        "price": current_price,
        "current_price": current_price,
        "previous_price": previous_price,
        "price_change": price_change,
        "price_change_percent": price_change_percent,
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
        "price_history": _price_history_to_response(history_entries),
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
            select(Product).where(Product.identity_key == identity_key).with_for_update()
        )
        product = result.scalar_one_or_none()

        now = datetime.now(timezone.utc)
        incoming_current = item["current_price"]
        incoming_original = item["original_price"]
        incoming_currency = item["currency"]

        if product is None:
            product = Product(identity_key=identity_key)
            session.add(product)
            is_new = True
            price_changed = False
            old_price = None
        else:
            is_new = False
            old_price = product.current_price
            price_changed = (
                old_price is not None
                and incoming_current is not None
                and old_price != incoming_current
            )

        product.product_name = item["product_name"]
        product.normalized_product_name = item["normalized_product_name"] or ""
        product.brand = item["brand"]
        product.model = item["model"]
        product.category = item["category"]
        product.variant = item["variant"]
        product.specifications = item["specifications"]
        product.description = item["description"]
        product.attributes = item["attributes"]
        # Never overwrite a valid stored price with invalid/null scraper data.
        if incoming_current is not None:
            if (not is_new) and price_changed:
                product.previous_price = old_price
            product.current_price = incoming_current
        elif is_new:
            product.current_price = None
        if incoming_original is not None or is_new:
            product.original_price = incoming_original
        product.discount_percentage = item["discount_percentage"]
        if incoming_currency or is_new:
            product.currency = incoming_currency
        if item["price_timestamp"] is not None or is_new:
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

        if price_changed:
            session.add(
                ProductPriceHistory(
                    product_id=product.id,
                    old_price=old_price,
                    new_price=incoming_current,
                    current_price=incoming_current,
                    original_price=incoming_original,
                    currency=incoming_currency or product.currency,
                    scraper_name=item["scraper_name"],
                    observed_at=now,
                    recorded_at=now,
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

    # Bound transactions and acquire row locks in stable order across searches.
    # Repeated observations retain the original per-item ordering.
    if len(products) > 1:
        for start in range(0, len(products), 25):
            chunk = products[start:start + 25]
            keys = [item.get("identity_key") for item in chunk]
            if (len(chunk) > 1 and all(keys) and len(set(keys)) == len(keys)
                    and all(item.get("product_name") for item in chunk)):
                try:
                    async with AsyncSessionLocal() as session:
                        ordered = sorted(chunk, key=lambda row: row["identity_key"])
                        await upsert_products(session, ordered)
                except Exception:
                    logger.exception("Batch write failed, isolating individual rows")
                else:
                    # Never replay a committed batch on a verification failure.
                    try:
                        async with AsyncSessionLocal() as session:
                            result = await session.execute(
                                select(Product.identity_key).where(Product.identity_key.in_(keys))
                            )
                            verified = set(result.scalars().all())
                    except Exception:
                        logger.exception("Batch verification failed")
                        verified = set()
                    for row, key in zip(chunk, keys):
                        if key in verified:
                            saved.append(key)
                        else:
                            failed.append({"title": row["product_name"], "identity_key": key,
                                           "error": "Committed product could not be verified."})
                    continue
            for row in chunk:
                outcome = await save_normalized_products([row])
                saved.extend(outcome["identities"])
                failed.extend(outcome["failed"])
        return {"saved": len(saved), "verified": len(saved), "failed": failed, "identities": saved}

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
        except Exception:
            logger.exception("Unable to persist product %s", title)
            failed.append(
                {
                    "title": title,
                    "identity_key": identity_key,
                    "error": "Product storage or verification failed.",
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
        .options(selectinload(Product.reviews), selectinload(Product.price_history))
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
