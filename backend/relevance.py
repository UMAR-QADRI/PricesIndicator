from __future__ import annotations

import logging
import re
import unicodedata

from typing import Any, Iterable

logger = logging.getLogger("prices_indicator.relevance")

STOP_WORDS = {
    "a", "an", "and", "for", "from", "in", "of", "on", "or", "the", "to", "with",
}

ACCESSORY_TOKENS = {
    "case", "cases", "cover", "covers", "protector", "charger", "cable", "holder",
    "screenprotector", "pouch", "stand", "mount",
}

CATEGORY_GROUPS: dict[str, set[str]] = {
    "snack": {
        "lays", "lay", "chip", "chips", "snack", "snacks", "potato", "crisp",
        "crisps", "doritos", "nachos", "cheetos",
    },
    "phone": {
        "iphone", "galaxy", "smartphone", "phone", "phones", "mobile", "android",
    },
    "laptop": {"laptop", "laptops", "notebook", "macbook", "chromebook"},
    "tv": {"television", "tv", "oled", "qled", "led"},
}

BRAND_HINTS: dict[str, str] = {
    "lays": "snack", "lay": "snack", "doritos": "snack", "chips": "snack",
    "iphone": "phone", "galaxy": "phone", "smartphone": "phone",
    "macbook": "laptop", "laptop": "laptop", "television": "tv",
}

STORAGE_RE = re.compile(r"^(\d+(?:\.\d+)?)\s*(gb|tb)$", re.IGNORECASE)


def normalize_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, (list, tuple, set)):
        return " ".join(normalize_text(item) for item in value)
    if isinstance(value, dict):
        return " ".join(normalize_text(item) for item in value.values())
    text = str(value)
    text = unicodedata.normalize("NFKD", text)
    text = text.replace("\u2019", "'").replace("\u2018", "'")
    text = text.replace("'", "")
    text = re.sub(r"[^a-zA-Z0-9]+", " ", text)
    return " ".join(text.lower().split())


def tokenize(value: Any) -> list[str]:
    return [token for token in normalize_text(value).split() if token]


def normalize_query(keyword: str) -> str:
    return " ".join(query_tokens(keyword))


def query_tokens(keyword: str) -> list[str]:
    return [token for token in tokenize(keyword) if token not in STOP_WORDS]


def identity_text(product: dict[str, Any]) -> str:
    fields = (
        "title", "name", "product_name", "brand", "model", "category",
        "product_type", "variant", "variants", "series",
    )
    parts: list[str] = []
    for key in fields:
        value = product.get(key)
        if isinstance(value, str) and value.strip():
            parts.append(value)
    return " ".join(parts)


def supporting_text(product: dict[str, Any]) -> str:
    fields = ("description", "highlights", "features", "specifications", "specs")
    parts: list[str] = []
    for key in fields:
        value = product.get(key)
        if value:
            parts.append(normalize_text(value))
    return " ".join(parts)


def product_title(product: dict[str, Any]) -> str:
    for key in ("title", "name", "product_name"):
        value = product.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return "<untitled product>"


def _storage_tokens(tokens: Iterable[str]) -> set[str]:
    result: set[str] = set()
    for token in tokens:
        match = STORAGE_RE.match(token)
        if match:
            result.add(f"{match.group(1)}{match.group(2).lower()}")
    return result


def _category_groups(tokens: Iterable[str]) -> set[str]:
    token_set = set(tokens)
    groups = {BRAND_HINTS[token] for token in token_set if token in BRAND_HINTS}
    for group, markers in CATEGORY_GROUPS.items():
        if token_set.intersection(markers):
            groups.add(group)
    return groups


def rejection_reason(
    tokens: list[str],
    product: dict[str, Any],
) -> str | None:
    if not tokens:
        return "empty search query"

    title = product_title(product)
    if title == "<untitled product>":
        return "missing product title"

    identity = set(tokenize(identity_text(product)))
    if not identity:
        return "missing product identity fields"

    query_storage = _storage_tokens(tokens)
    product_storage = _storage_tokens(identity)
    if query_storage and product_storage and not query_storage.intersection(product_storage):
        return (
            "different variant: expected "
            + ", ".join(sorted(query_storage))
            + ", got "
            + ", ".join(sorted(product_storage))
        )

    missing = [token for token in tokens if token not in identity]
    if missing:
        return "missing query token(s): " + ", ".join(missing)

    query_groups = _category_groups(tokens)
    if query_groups:
        for group in sorted(query_groups):
            markers = CATEGORY_GROUPS.get(group, set())
            if not identity.intersection(markers):
                return f"product is not in the expected '{group}' category"
            for other_group, other_markers in CATEGORY_GROUPS.items():
                if other_group == group:
                    continue
                strong = {marker for marker in other_markers if marker not in markers}
                if identity.intersection(strong):
                    return (
                        f"conflicting '{other_group}' product category for a '{group}' query"
                    )

        if not set(tokens).intersection(ACCESSORY_TOKENS):
            if identity.intersection(ACCESSORY_TOKENS):
                return "product is an accessory, not the requested product"

    if not identity.intersection(tokens):
        if not set(tokenize(supporting_text(product))).issuperset(tokens):
            return "no matching product attributes"
    return None


def is_relevant(tokens: list[str], product: dict[str, Any]) -> bool:
    return rejection_reason(tokens, product) is None


def validate_products(
    keyword: str,
    products: list[dict[str, Any]],
    scraper_name: str,
) -> tuple[list[dict[str, Any]], list[dict[str, str]]]:
    tokens = query_tokens(keyword)
    relevant: list[dict[str, Any]] = []
    rejected: list[dict[str, str]] = []

    for product in products:
        if not isinstance(product, dict):
            rejected.append(
                {
                    "keyword": keyword,
                    "scraper": scraper_name,
                    "title": "<invalid product object>",
                    "reason": "invalid product object",
                }
            )
            logger.warning(
                "Rejected product keyword=%s scraper=%s title=%s reason=%s",
                keyword,
                scraper_name,
                "<invalid product object>",
                "invalid product object",
            )
            continue

        reason = rejection_reason(tokens, product)
        if reason is None:
            relevant.append(product)
            continue

        title = product_title(product)
        record = {
            "keyword": keyword,
            "scraper": scraper_name,
            "title": title,
            "reason": reason,
        }
        rejected.append(record)
        logger.warning(
            "Rejected product keyword=%s scraper=%s title=%s reason=%s",
            keyword,
            scraper_name,
            title,
            reason,
        )

    return relevant, rejected
