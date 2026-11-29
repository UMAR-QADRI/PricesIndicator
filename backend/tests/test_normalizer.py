from product_normalizer import (
    extract_image_urls,
    normalize_product,
    normalize_reviews,
    parse_price,
)


def test_price_parsing_keeps_missing_values_null():
    assert parse_price("PKR 12,999") == 12999
    assert parse_price(None) is None
    assert parse_price("") is None


def test_review_images_are_normalized_without_losing_info():
    reviews = normalize_reviews(
        [
            {
                "author": "Ahmed",
                "rating": 4,
                "text": "Good product",
                "images": ["https://example.com/a.jpg", "not-an-image", "https://example.com/b.png"],
            },
            {"author": "Sara", "reviewRating": {"ratingValue": 5}, "photos": [{"url": "//cdn.example.com/c.webp"}]},
            "No reviews",
        ]
    )

    assert len(reviews) == 2
    assert reviews[0]["images"] == [
        "https://example.com/a.jpg",
        "https://example.com/b.png",
    ]
    assert reviews[1]["rating"] == 5
    assert reviews[1]["images"] == ["https://cdn.example.com/c.webp"]
    assert reviews[0]["source"]["author"] == "Ahmed"


def test_extract_image_urls_ignores_serialized_json_text():
    assert extract_image_urls('{"url": "https://example.com/a.jpg"}') == []


def test_variants_get_distinct_identity_keys():
    base = {
        "title": "Apple iPhone 17 Pro Max 256GB",
        "brand": "Apple",
        "price": "PKR 399,999",
        "product_url": "https://example.com/iphone-256",
        "seller": "Example Store",
    }
    other = dict(base, title="Apple iPhone 17 Pro Max 512GB", product_url="https://example.com/iphone-512")

    first = normalize_product(base, "daraz", "Daraz", "iPhone 17 Pro Max")
    second = normalize_product(other, "daraz", "Daraz", "iPhone 17 Pro Max")

    assert first["identity_key"] != second["identity_key"]
    assert first["current_price"] == 399999
    assert first["marketplace_name"] == "Daraz"
    assert first["search_tokens"]


def test_missing_fields_are_null_not_fabricated():
    product = normalize_product({"title": "Unknown Product"}, "shopon", "Shopon.pk", "Unknown")

    assert product["price_timestamp"] is None
    assert product["rating"] is None
    assert product["review_count"] is None
    assert product["reviews"] == []
