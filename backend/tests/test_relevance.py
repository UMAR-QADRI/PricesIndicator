from relevance import normalize_query, query_tokens, validate_products


def test_lays_products_only():
    products = [
        {"title": "Lay's Classic Chips", "brand": "Lay's"},
        {"title": "Lay's Salted Potato Chips"},
        {"title": "iPhone 17 Pro Max"},
        {"title": "Samsung Galaxy S25 Ultra"},
        {"title": "Lays Branded iPhone Case", "category": "Phone Accessories"},
    ]

    relevant, rejected = validate_products("Lays", products, "Daraz")

    assert [product["title"] for product in relevant] == [
        "Lay's Classic Chips",
        "Lay's Salted Potato Chips",
    ]
    assert len(rejected) == 3
    assert all(record["keyword"] == "Lays" for record in rejected)
    assert all(record["scraper"] == "Daraz" for record in rejected)
    assert all(record["reason"] for record in rejected)


def test_iphone_variants_are_not_merged():
    products = [
        {"title": "iPhone 17 Pro Max"},
        {"title": "Apple iPhone 17 Pro Max 256GB"},
        {"title": "iPhone 17 Pro"},
        {"title": "iPhone 16 Pro Max"},
        {"title": "Samsung S25 Ultra"},
    ]

    relevant, _ = validate_products("iPhone 17 Pro Max", products, "PriceOye")

    assert [product["title"] for product in relevant] == [
        "iPhone 17 Pro Max",
        "Apple iPhone 17 Pro Max 256GB",
    ]


def test_storage_variant_mismatch_is_rejected():
    products = [
        {"title": "Apple iPhone 17 Pro Max 256GB"},
        {"title": "Apple iPhone 17 Pro Max 512GB"},
    ]

    relevant, rejected = validate_products("iPhone 17 Pro Max 256GB", products, "Telemart")

    assert len(relevant) == 1
    assert "256GB" in relevant[0]["title"]
    assert "different variant" in rejected[0]["reason"]


def test_iphone_query_never_returns_food():
    products = [
        {"title": "Lay's Classic Chips", "brand": "Lay's"},
        {"title": "Apple iPhone 17 Pro Max"},
    ]

    relevant, _ = validate_products("iPhone", products, "Daraz")

    assert [product["title"] for product in relevant] == ["Apple iPhone 17 Pro Max"]


def test_query_normalization():
    assert normalize_query("Lay's  Classic!!!") == "lays classic"
    assert query_tokens("iPhone 17 Pro Max") == ["iphone", "17", "pro", "max"]
