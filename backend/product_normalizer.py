from __future__ import annotations

import hashlib
import re

from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Any, Iterable

from relevance import normalize_text, query_tokens, tokenize

IMAGE_KEYS = {
    "image", "images", "image_url", "image_url", "imageurl", "photo", "photos",
    "picture", "pictures", "thumbnail", "thumbnails", "review_images",
    "reviewimage", "media", "attachments", "url", "src", "contenturl",
    "content_url",
}
SKIP_ATTRIBUTE_KEYS = {
    "title", "name", "product_name", "price", "original_price", "discount",
    "discount_percentage", "currency", "image", "images", "product_image",
    "additional_images", "product_url", "url", "link", "brand", "model",
    "category", "variant", "variants", "specifications", "specs", "description",
    "reviews", "review_details", "review", "customer_reviews", "rating",
    "rating_count", "review_count", "availability", "in_stock", "stock_status",
    "seller", "seller_name", "seller_rating", "platform", "website", "source",
    "store", "marketplace", "marketplace_product_id", "product_id", "sku",
    "timestamp", "price_timestamp", "updated_at", "last_fetched_at",
    "created_at", "search_keyword", "scraper_name", "attributes",
}


def _clean(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, str):
        text = " ".join(value.split())
        return text or None
    if isinstance(value, (int, float, Decimal)):
        return str(value)
    return None


def _first(product: dict[str, Any], keys: Iterable[str]) -> str | None:
    for key in keys:
        value = _clean(product.get(key))
        if value:
            return value
    return None


def _valid_image_url(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    url = " ".join(value.split())
    if url.startswith("//"):
        return "https:" + url
    if not re.match(r"^(https?://|data:image/)", url, re.IGNORECASE):
        return None
    if url.startswith("data:image/"):
        return url if len(url) <= 500_000 else None
    lower = url.lower()
    if re.search(r"\.(png|jpe?g|webp|gif|avif|svg)(?:[?#]|$)", lower):
        return url
    if "/image" in lower or "image=" in lower or "image_url=" in lower:
        return url
    return None


def extract_image_urls(value: Any) -> list[str]:
    found: list[str] = []
    seen: set[str] = set()

    def walk(item: Any) -> None:
        if isinstance(item, str):
            url = _valid_image_url(item)
            if url and url not in seen:
                seen.add(url)
                found.append(url)
            return
        if isinstance(item, (list, tuple, set)):
            for child in item:
                walk(child)
            return
        if isinstance(item, dict):
            for key, child in item.items():
                if str(key).lower() in IMAGE_KEYS or isinstance(child, (dict, list, tuple)):
                    walk(child)

    walk(value)
    return found


def parse_price(value: Any) -> Decimal | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, Decimal):
        return value
    if isinstance(value, (int, float)):
        return Decimal(str(value))
    text = str(value).strip()
    if not text:
        return None
    match = re.search(r"(\d[\d,]*(?:\.\d+)?)", text)
    if not match:
        return None
    try:
        return Decimal(match.group(1).replace(",", ""))
    except InvalidOperation:
        return None


def parse_number(value: Any) -> Decimal | None:
    return parse_price(value)


def parse_count(value: Any) -> int | None:
    number = parse_number(value)
    if number is None:
        return None
    return int(number)


def parse_datetime(value: Any) -> datetime | None:
    text = _clean(value)
    if not text:
        return None
    candidate = text.replace("Z", "+00:00")
    try:
        parsed = datetime.fromisoformat(candidate)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed


def normalize_reviews(value: Any) -> list[dict[str, Any]]:
    if isinstance(value, str):
        return []
    if isinstance(value, dict):
        for key in ("reviews", "review_details", "customer_reviews"):
            nested = value.get(key)
            if isinstance(nested, (list, tuple)):
                value = nested
                break
        else:
            value = [value]
    if not isinstance(value, (list, tuple)):
        return []

    reviews: list[dict[str, Any]] = []
    for item in value:
        if not isinstance(item, dict):
            continue
        author = _first(item, ("author", "name", "user", "reviewer", "customer"))
        rating_value = item.get("rating") or item.get("review_rating") or item.get("score")
        review_rating = item.get("reviewRating")
        if rating_value is None and isinstance(review_rating, dict):
            rating_value = review_rating.get("ratingValue")
        rating = parse_number(rating_value)
        title = _first(item, ("title", "heading", "subject"))
        text = _first(item, ("text", "review_text", "reviewBody", "body", "content", "comment", "description"))
        date = _first(item, ("date", "date_published", "datePublished", "created_at", "time"))
        image_value: list[Any] = []
        for key in IMAGE_KEYS:
            if key in item:
                image_value.append(item[key])
        images = extract_image_urls(image_value)

        reviews.append(
            {
                "author": author,
                "rating": rating,
                "title": title,
                "text": text,
                "date": date,
                "images": images,
                "source": dict(item),
            }
        )
    return reviews


def _variant(product: dict[str, Any]) -> str | None:
    variant = _first(product, ("variant", "variation", "option", "color", "colour", "storage"))
    if variant:
        return variant
    variants = product.get("variants")
    if isinstance(variants, dict):
        parts = [_clean(value) for value in variants.values()]
        return ", ".join(part for part in parts if part) or None
    if isinstance(variants, (list, tuple)):
        parts = []
        for item in variants:
            if isinstance(item, dict):
                value = _first(item, ("title", "name", "value", "option"))
            else:
                value = _clean(item)
            if value:
                parts.append(value)
        return ", ".join(parts) or None
    return None


def _specifications(product: dict[str, Any]) -> dict[str, Any] | None:
    value = product.get("specifications")
    if value is None:
        value = product.get("specs")
    if isinstance(value, dict):
        cleaned = {str(key): val for key, val in value.items() if val not in (None, "", [], {})}
        return cleaned or None
    if isinstance(value, (list, tuple)):
        items = []
        for item in value:
            if isinstance(item, dict):
                key = _first(item, ("key", "label", "name", "title"))
                val = _first(item, ("value", "text", "detail")) or item.get("value")
                if key and val not in (None, "", [], {}):
                    items.append({key: val})
            else:
                text = _clean(item)
                if text:
                    items.append(text)
        return {"items": items} if items else None
    return None


def normalize_product(
    product: dict[str, Any],
    scraper_id: str,
    scraper_name: str,
    keyword: str,
) -> dict[str, Any]:
    title = _first(product, ("title", "name", "product_name")) or ""
    brand = _first(product, ("brand", "brand_name", "manufacturer"))
    model = _first(product, ("model", "model_name", "model_number", "mpn"))
    category = _first(product, ("category", "product_type", "type"))
    variant = _variant(product)
    normalized_name = normalize_text(
        " ".join(part for part in (brand, model, title, variant) if part)
    )

    price = parse_price(product.get("current_price") or product.get("price"))
    original_price = parse_price(product.get("original_price"))
    discount = parse_number(product.get("discount_percentage") or product.get("discount"))
    currency = _first(product, ("currency",)) or None

    marketplace_name = _first(
        product, ("platform", "website", "source", "store", "marketplace_name")
    ) or scraper_name
    marketplace_product_id = _first(
        product,
        ("marketplace_product_id", "product_id", "item_id", "sku", "id"),
    )
    product_url = _first(product, ("product_url", "url", "link", "product_link"))

    image = _valid_image_url(product.get("image") or product.get("product_image"))
    additional = extract_image_urls(product.get("additional_images") or product.get("images") or [])
    if image and image not in additional:
        additional.insert(0, image)

    availability = _first(product, ("availability", "stock_status", "stock"))
    stock_status = _first(product, ("stock_status", "stock"))
    rating = parse_number(product.get("rating"))
    review_count = parse_count(product.get("review_count") or product.get("rating_count"))
    seller_name = _first(product, ("seller_name", "seller", "vendor", "merchant", "shop"))
    price_timestamp = parse_datetime(
        product.get("price_timestamp") or product.get("timestamp") or product.get("updated_at")
    )
    last_fetched_at = parse_datetime(product.get("last_fetched_at"))

    identity_source = "|".join(
        filter(
            None,
            [
                marketplace_name.lower(),
                (marketplace_product_id or "").lower(),
                (product_url or "").lower(),
                normalized_name,
                (variant or "").lower(),
                (seller_name or "").lower(),
            ],
        )
    )
    identity_key = hashlib.sha256(identity_source.encode("utf-8")).hexdigest()[:64]
    has_identifier = bool(marketplace_product_id or product_url or normalized_name)

    attributes = {
        str(key): value
        for key, value in product.items()
        if key not in SKIP_ATTRIBUTE_KEYS and value not in (None, "", [], {})
    }

    return {
        "identity_key": identity_key if has_identifier else None,
        "product_name": title,
        "normalized_product_name": normalized_name,
        "brand": brand,
        "model": model,
        "category": category,
        "variant": variant,
        "specifications": _specifications(product),
        "description": _clean(product.get("description")),
        "attributes": attributes or None,
        "current_price": price,
        "original_price": original_price,
        "discount_percentage": discount,
        "currency": currency,
        "price_timestamp": price_timestamp,
        "marketplace_name": marketplace_name,
        "seller_name": seller_name,
        "product_url": product_url,
        "marketplace_product_id": marketplace_product_id,
        "product_image": image,
        "additional_images": additional,
        "availability": availability,
        "stock_status": stock_status,
        "rating": rating,
        "review_count": review_count,
        "reviews": normalize_reviews(
            product.get("reviews")
            or product.get("review_details")
            or product.get("customer_reviews")
            or []
        ),
        "search_keyword": keyword,
        "scraper_name": scraper_id,
        "scraper_display_name": scraper_name,
        "search_tokens": query_tokens(keyword) + tokenize(normalized_name),
        "source_title": title,
        "source_price": _clean(product.get("price") or product.get("current_price")),
        "source_original_price": _clean(product.get("original_price")),
        "source_discount": _clean(product.get("discount")),
    }
