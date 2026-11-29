from __future__ import annotations

import re

from relevance import normalize_query

AUTO_CATEGORY = "auto"
GENERAL_CATEGORY = "general"

CATEGORY_LABELS: dict[str, str] = {
    AUTO_CATEGORY: "Auto Detect",
    "mobiles": "Mobiles",
    "laptops": "Laptops",
    "electronics": "Electronics",
    "home_appliances": "Home Appliances",
    "groceries": "Groceries",
    "beauty_personal_care": "Beauty & Personal Care",
    GENERAL_CATEGORY: "General / Other",
}

CATEGORY_SCRAPERS: dict[str, tuple[str, ...]] = {
    "mobiles": (
        "priceoye",
        "telex",
        "shopive",
        "daraz",
        "mega",
    ),
    "laptops": (
        "priceoye",
        "telex",
        "shopive",
        "daraz",
    ),
    "electronics": (
        "daraz",
        "priceoye",
        "telex",
        "shopive",
        "mega",
    ),
    "home_appliances": (
        "daraz",
        "naheed",
        "metro",
        "alfatah",
        "chasevalue",
        "shopon",
    ),
    "groceries": (
        "daraz",
        "naheed",
        "metro",
        "alfatah",
        "chasevalue",
        "shopon",
        "dwatson",
    ),
    "beauty_personal_care": (
        "dwatson",
        "daraz",
        "naheed",
        "alfatah",
        "shopon",
    ),
    GENERAL_CATEGORY: (
        "daraz",
        "alfatah",
        "chasevalue",
        "dwatson",
        "mega",
        "metro",
        "naheed",
        "priceoye",
        "shopive",
        "shopon",
        "telex",
    ),
}

_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "laptops",
        re.compile(
            r"\b(laptop|notebook|pavilion|thinkpad|macbook|ideapad|aspire|xps|chromebook|legion|vivobook|zenbook|elitebook)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "mobiles",
        re.compile(
            r"\b(iphone|samsung\s+galaxy|galaxy\s+s\d|galaxy\s+a\d|mobile|phone|smartphone|pixel|redmi|realme|oppo|vivo|oneplus|xiaomi|infinix|tecno|huawei|nokia|iphone\s+\d+|android)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "home_appliances",
        re.compile(
            r"\b(refrigerator|fridge|freezer|air\s*conditioner|\bac\b|washing\s+machine|dryer|oven|microwave|dishwasher|geyser|water\s+heater|cooler|fan|heater|vacuum|air\s+fryer|kettle|blender|mixer|iron)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "groceries",
        re.compile(
            r"\b(lays|chips|harpic|detergent|biscuit|biscuits|milk|rice|sugar|flour|tea|coffee|snack|snacks|grocery|groceries|cleaner|cleaning|toilet\s+cleaner|surface\s+cleaner|dish\s+soap|laundry|surf|oil|pasta|noodles|cereal|bread|eggs|water|juice)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "beauty_personal_care",
        re.compile(
            r"\b(perfume|shampoo|conditioner|skincare|cream|lotion|soap|beauty|makeup|lipstick|serum|sunscreen|deodorant|nail|panadol|medicine|tablet|vitamin|first\s+aid|bandage|pharmacy)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "electronics",
        re.compile(
            r"\b(tv|television|monitor|display|camera|headphone|headphones|earbuds|speaker|smartwatch|watch|tablet|ipad|playstation|ps5|xbox|laptop|mouse|keyboard|charger|power\s+bank|drone)\b",
            re.IGNORECASE,
        ),
    ),
)


def normalize_category(value: str | None) -> str:
    if not value:
        return AUTO_CATEGORY
    raw = value.strip().lower().replace("-", "_").replace(" ", "_")
    aliases = {
        "auto": AUTO_CATEGORY,
        "auto_detect": AUTO_CATEGORY,
        "phone": "mobiles",
        "phone_mobile": "mobiles",
        "mobile": "mobiles",
        "cell_phones": "mobiles",
        "notebook": "laptops",
        "home_appliance": "home_appliances",
        "appliances": "home_appliances",
        "household": "groceries",
        "household_cleaning": "groceries",
        "grocery": "groceries",
        "beauty": "beauty_personal_care",
        "personal_care": "beauty_personal_care",
        "beauty_and_personal_care": "beauty_personal_care",
        "other": GENERAL_CATEGORY,
        "general_other": GENERAL_CATEGORY,
    }
    raw = aliases.get(raw, raw)
    if raw in CATEGORY_LABELS:
        return raw
    return AUTO_CATEGORY


def category_label(category: str) -> str:
    return CATEGORY_LABELS.get(category, CATEGORY_LABELS[GENERAL_CATEGORY])


def detect_category(keyword: str) -> str:
    normalized = normalize_query(keyword)
    if not normalized:
        return GENERAL_CATEGORY

    text = normalized if isinstance(normalized, str) else " ".join(normalized)
    for category, pattern in _PATTERNS:
        if pattern.search(text):
            return category
    return GENERAL_CATEGORY


def resolve_category(keyword: str, requested_category: str | None) -> tuple[str, str]:
    requested = normalize_category(requested_category)
    if requested != AUTO_CATEGORY:
        return requested, "manual"
    return detect_category(keyword), "auto"


def get_applicable_scrapers(
    category: str,
    requested_scraper_ids: list[str],
    enabled_scraper_ids: set[str] | None = None,
) -> list[str]:
    category = normalize_category(category)
    mapping = CATEGORY_SCRAPERS.get(category, CATEGORY_SCRAPERS[GENERAL_CATEGORY])
    requested = list(dict.fromkeys(requested_scraper_ids))

    applicable = [
        scraper_id
        for scraper_id in mapping
        if scraper_id in requested
        and (enabled_scraper_ids is None or scraper_id in enabled_scraper_ids)
    ]
    return applicable
