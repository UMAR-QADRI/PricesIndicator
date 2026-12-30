"""Conservative query-relative identities for the final, capped search results."""

import re

from product_normalizer import parse_price
from relevance import normalize_text, product_title


def words(value):
    text = str(value or "").replace("+", " plus ")
    text = re.sub(r"(?<=\d)\.(?=\d)", "point", text)
    text = re.sub(
        r"(\d) (gb|tb|mb|ml|kg|g|inch|mm|mah|hz|cm)\b", r"\1\2", normalize_text(text)
    )
    return re.sub(r"\b(\d+gb) (?:plus )?(?=\d+(?:gb|tb)\b)", r"\1 ram ", text)


def classify(query, item):
    title = words(product_title(item))
    brand = words(item.get("brand"))
    if brand and not title.startswith(brand + " ") and query.startswith(brand + " "):
        title = brand + " " + title
    if (
        not brand
        and query.startswith("samsung galaxy ")
        and title.startswith("galaxy ")
    ):
        title = "samsung " + title
    if brand and f" {brand} " not in f" {title} ":
        return "uncertain", None
    specs = item.get("specifications") or item.get("specs") or {}
    if not isinstance(specs, dict):
        return "uncertain", None
    fields = [
        (words(k).replace("colour", "color"), words(v)) for k, v in specs.items() if v
    ]
    fields.extend(
        (words(k).replace("colour", "color"), words(v))
        for k, v in item.items()
        if v
        and words(k)
        in {
            "model",
            "model number",
            "mpn",
            "brand",
            "variant",
            "color",
            "colour",
            "ram",
            "size",
            "storage",
            "capacity",
            "weight",
            "condition",
            "pack",
            "network",
        }
    )
    # A missing title suffix must be independently supplied by the listing.
    for key, val in fields:
        if (
            key in {"storage", "capacity", "size", "variant", "color"}
            and query == title + " " + val
        ):
            title = query
    # Require the complete model phrase. Only independently recognizable
    # variant qualifiers may extend it. Short category searches stay uncertain.
    if not (title == query or title.startswith(query + " ")):
        return "different", None
    if len(query.split()) < 2 or not re.search(r"\d", query):
        return "uncertain", None
    if not re.search(r"\b(?:[a-z]+\d+\w*|\d+[a-z]+|\d+)\b", query):
        return "uncertain", None
    extra = title[len(query) :].strip()
    if extra and not re.fullmatch(
        r"(?:black|white|blue|green|red|silver|gold|grey|gray|pink|purple|titanium|\d+gb ram)(?: (?:black|white|blue|green|red|silver|gold|grey|gray|pink|purple|titanium))*",
        extra,
    ):
        return "uncertain", None
    parts = set()
    for key, val in fields:
        if key == "ram" and not val.endswith(" ram"):
            val += " ram"
        if not val or re.search(r"\b(?:unknown|assorted|various|unspecified)\b", val):
            return "uncertain", None
        if f" {val} " in f" {title} ":
            continue
        if (
            key in {"model", "model number", "mpn"}
            and re.search(r"\b(?:s|a|iphone|pixel)\s*\d{1,3}\b", val)
            and not set(val.split()).issubset(query.split())
        ):
            return "different", None
        if key == "model" or (
            key in {"model number", "mpn"} and set(val.split()) & set(query.split())
        ):
            return "different", None
        if key in {"color", "storage", "variant", "ram"}:
            parts.add(val)
        else:
            parts.add(f"{key} {val}")
    label = " | ".join([title, *sorted(parts)])
    if re.search(
        r"\b(?:iphone|galaxy [as]\d+|pixel \d+|redmi)\b", label
    ) and not re.search(r"\b\d+(?:gb|tb)\b(?! ram)", label):
        return "uncertain", None
    for pattern in (
        r"\b\d+(?:gb|tb)\b(?! ram)",
        r"\b\d+gb ram\b",
        r"\b(?:white|black|green|red|blue|gold|silver|purple|pink|grey|gray)\b",
        r"\b\d+(?:ml|kg|g|inch|mm|cm)\b",
    ):
        if len(set(re.findall(pattern, label))) > 1:
            return "different", None
    return "confirmed", label


def amount(item):
    value = item.get("price", item.get("current_price"))
    currency = str(item.get("currency") or "").strip().upper()
    match = re.fullmatch(
        r"(?:(PKR|RS\.?|USD|EUR|GBP)\s*)?((?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d{1,2})?)",
        str(value).strip().upper(),
    )
    if not match:
        return None
    prefix = match[1]
    if prefix in {"RS", "RS."}:
        prefix = "PKR"
    if prefix and currency and prefix != currency:
        return None
    number = parse_price(match[2].replace(",", ""))
    if number and 0 < number < 10**12:
        return float(number)
    return None


MODEL_SUFFIXES = {"pro", "max", "plus", "ultra", "mini", "lite", "fe", "se", "air"}
ACCESSORIES = {
    "case",
    "cover",
    "protector",
    "glass",
    "charger",
    "cable",
    "skin",
    "sleeve",
    "battery",
    "adapter",
    "replacement",
    "bag",
    "housing",
    "tempered",
    "stand",
    "dock",
    "docking",
    "pouch",
    "backpack",
}
VARIANT_FIELDS = {
    "variant",
    "storage",
    "capacity",
    "ram",
    "memory",
    "color",
    "colour",
    "size",
    "pta",
    "pta status",
    "network",
    "condition",
    "processor",
    "ssd",
}


def keyword_details(query, item):
    """Match the requested model independently of exact configuration groups."""
    title = words(product_title(item))
    brand = words(item.get("brand"))
    model = words(item.get("model"))
    number = words(item.get("model_number") or item.get("mpn"))
    requested = set(query.split())
    identity = set(f"{brand} {title} {model} {number}".split())
    if not requested or not title or title == "untitled product":
        return False, ""
    if not brand and "galaxy" in identity and "galaxy" in requested:
        identity.add("samsung")
    if (identity - requested) & ACCESSORIES:
        return False, ""
    # Model suffixes distinguish e.g. Note 14 from Note 14 Pro. Generic
    # category queries such as HP Laptop can include multiple model families.
    if any(c.isdigit() for c in query):
        if (identity - requested) & MODEL_SUFFIXES:
            return False, ""
        for field in (title, model, number):
            for family, version in re.findall(
                r"\b(iphone|galaxy|note|pixel) ([a-z]?\d+)\b", field
            ):
                if family in requested and version not in requested:
                    return False, ""
        if re.fullmatch(r"[a-z]?\d+", model) and model not in requested:
            return False, ""
    if (
        "iphone" in requested
        and brand
        and brand not in {"apple", "iphone", "apple iphone"}
    ):
        return False, ""
    if "samsung" in requested and brand and "samsung" not in brand.split():
        return False, ""
    if "hp" in requested and brand and not ({"hp", "hewlett"} & set(brand.split())):
        return False, ""
    specs = item.get("specifications") or item.get("specs")
    fields = list(item.items())
    if isinstance(specs, dict):
        fields.extend(specs.items())
    details = []
    for key, value in fields:
        name = words(key)
        if (
            name not in VARIANT_FIELDS
            or not isinstance(value, (str, float, int))
            or not str(value).strip()
        ):
            continue
        detail = f"{name.upper() if name in {'ram', 'pta', 'ssd'} else name.capitalize()}: {value}"
        if detail not in details:
            details.append(detail)
        # Supplement only variant terms. A specification cannot supply a
        # missing model identifier or turn a different model into a match.
        if name in {
            "storage",
            "capacity",
            "ram",
            "memory",
            "size",
            "color",
            "colour",
            "pta",
            "pta status",
        }:
            identity.update(
                token
                for token in words(value).split()
                if token not in MODEL_SUFFIXES and not token.isdigit()
            )
    if not requested.issubset(identity):
        return False, ""
    if "pta" in requested and "non" not in requested and "non pta" in title:
        return False, ""
    # The full listing title is already rendered above the structured details.
    return True, " | ".join(details)


def compare_results(keyword, results):
    query = words(keyword)
    groups = {}
    for source, listings in results.items():
        for index, item in enumerate(listings):
            try:
                status, label = classify(query, item)
            except (TypeError, ValueError, RecursionError):
                status, label = "uncertain", None
            eligible, details = keyword_details(query, item)
            item.update(
                keyword_match=eligible,
                variant_details=details,
                match_status=status,
                equivalence_group=label,
                comparison_price=amount(item),
            )
            if label:
                groups.setdefault(label, []).append({"source": source, "index": index})
    return groups
