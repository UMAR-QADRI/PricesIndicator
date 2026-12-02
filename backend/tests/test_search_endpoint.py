import os
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

os.environ.setdefault("DATABASE_URL", "postgresql+asyncpg://user:pass@localhost:5432/prices")
os.environ.setdefault("JWT_SECRET_KEY", "test-secret-key")

import pytest
from fastapi import HTTPException

import category_service
import main
from main import ScraperSearchRequest


class FakeUser:
    id = 1
    role = "user"


class FakeDb:
    pass


@pytest.fixture()
def no_cache(monkeypatch):
    async def set_cached(*args, **kwargs):
        return None

    async def no_analytics(*args, **kwargs):
        return None

    monkeypatch.setattr(main, "set_cached_search", set_cached)
    monkeypatch.setattr(main, "record_search_event", no_analytics)
    monkeypatch.setattr(main, "update_search_event_source", no_analytics)
    monkeypatch.setattr(main, "record_scraper_executions", no_analytics)


@pytest.mark.asyncio
async def test_scraper_results_are_validated_normalized_saved_and_cached(monkeypatch, no_cache):
    scraper_payload = {
        "keyword": "Lays",
        "results": {
            "daraz": [
                {"title": "Lay's Classic Chips", "price": "PKR 350", "product_url": "https://example.com/lays"},
                {"title": "iPhone 17 Pro Max", "price": "PKR 400000"},
            ]
        },
        "errors": {},
        "statuses": {"daraz": "success"},
    }

    async def fake_scrapers(*args, **kwargs):
        return scraper_payload

    saved = []

    async def fake_save(products):
        saved.extend(products)
        return {
            "saved": len(products),
            "verified": len(products),
            "failed": [],
            "identities": [f"identity-{index}" for index in range(len(products))],
        }

    cached = []

    async def capture_cache(keyword, scraper_ids, limit, payload, category, options):
        cached.append(payload)

    async def fake_coverage(*args, **kwargs):
        return {}

    async def fake_record_coverage(*args, **kwargs):
        return None

    monkeypatch.setattr(main, "search_relevant_products", fake_no_db_results)
    monkeypatch.setattr(main, "get_search_coverage", fake_coverage)
    monkeypatch.setattr(main, "record_search_coverage", fake_record_coverage)
    monkeypatch.setattr(main, "search_scrapers", fake_scrapers)
    monkeypatch.setattr(main, "save_normalized_products", fake_save)
    monkeypatch.setattr(main, "set_cached_search", capture_cache)

    response = await main.search_scraper_products(
        ScraperSearchRequest(keyword="Lays", scrapers=["daraz"]),
        FakeUser(),
        FakeDb(),
    )

    assert [product["title"] for product in response["results"]["daraz"]] == ["Lay's Classic Chips"]
    assert response["category"] == "groceries"
    assert response["statuses"]["daraz"] == "success"
    assert len(saved) == 1
    assert saved[0]["normalized_product_name"] == "lays classic chips"
    assert cached and cached[0]["results"]["daraz"][0]["title"] == "Lay's Classic Chips"


async def fake_no_db_results(*args, **kwargs):
    return {}


@pytest.mark.asyncio
async def test_database_hit_without_coverage_skips_scrapers(monkeypatch, no_cache):
    fetched_at = datetime.now(timezone.utc).isoformat()
    db_payload = {
        "daraz": [
            {
                "title": "Cached Lay's Chips",
                "brand": "Lay's",
                "scraper_name": "daraz",
                "product_url": "https://example.com/cached-lays",
                "last_fetched_at": fetched_at,
            }
        ]
    }

    async def fake_db(*args, **kwargs):
        return db_payload

    async def fake_coverage(*args, **kwargs):
        return {}

    called = []

    async def fake_scrapers(*args, **kwargs):
        called.append(kwargs)
        return {
            "keyword": "Lays",
            "results": {"daraz": [{"title": "Fresh Lay's Classic Chips"}]},
            "errors": {},
            "statuses": {"daraz": "success"},
        }

    monkeypatch.setattr(main, "search_relevant_products", fake_db)
    monkeypatch.setattr(main, "get_search_coverage", fake_coverage)
    monkeypatch.setattr(main, "search_scrapers", fake_scrapers)

    response = await main.search_scraper_products(
        ScraperSearchRequest(keyword="Lays", scrapers=["daraz"]),
        FakeUser(),
        FakeDb(),
    )

    assert not called
    assert response["source"] == "database"
    assert response["results"]["daraz"][0]["title"] == "Cached Lay's Chips"


@pytest.mark.asyncio
async def test_database_results_do_not_skip_scrapers(monkeypatch, no_cache):
    db_payload = {
        "daraz": [
            {
                "title": "Lay's Stored Chips",
                "brand": "Lay's",
                "scraper_name": "daraz",
                "product_url": "https://example.com/stored-lays",
            }
        ]
    }

    async def fake_db(*args, **kwargs):
        return db_payload

    called = []

    async def fake_scrapers(*args, **kwargs):
        called.append(kwargs)
        return {
            "keyword": "Lays",
            "results": {
                "daraz": [
                    {
                        "title": "Lay's Fresh Chips",
                        "price": "PKR 350",
                        "product_url": "https://example.com/fresh-lays",
                    }
                ]
            },
            "errors": {},
            "statuses": {"daraz": "success"},
        }

    async def fake_save(products):
        return {
            "saved": len(products),
            "verified": len(products),
            "failed": [],
            "identities": [f"identity-{index}" for index in range(len(products))],
        }

    async def fake_coverage(*args, **kwargs):
        return {}

    async def fake_record_coverage(*args, **kwargs):
        return None

    monkeypatch.setattr(main, "search_relevant_products", fake_db)
    monkeypatch.setattr(main, "get_search_coverage", fake_coverage)
    monkeypatch.setattr(main, "record_search_coverage", fake_record_coverage)
    monkeypatch.setattr(main, "search_scrapers", fake_scrapers)
    monkeypatch.setattr(main, "save_normalized_products", fake_save)

    response = await main.search_scraper_products(
        ScraperSearchRequest(keyword="Lays", scrapers=["daraz"]),
        FakeUser(),
        FakeDb(),
    )

    assert called and called[0]["scraper_ids"] == ["daraz"]
    assert response["source"] == "mixed"
    titles = [product["title"] for product in response["results"]["daraz"]]
    assert "Lay's Fresh Chips" in titles


@pytest.mark.asyncio
async def test_fresh_complete_database_results_skip_scrapers(monkeypatch, no_cache):
    db_payload = {
        "daraz": [
            {
                "title": "Lay's Stored Chips",
                "brand": "Lay's",
                "scraper_name": "daraz",
                "product_url": "https://example.com/stored-lays",
            }
        ]
    }
    future = datetime.now(timezone.utc) + timedelta(minutes=30)
    coverage = {
        main.coverage_identity("Lays", "groceries", "daraz"): SimpleNamespace(
            status="success",
            fresh_until=future,
        )
    }

    async def fake_db(*args, **kwargs):
        return db_payload

    async def fake_get_coverage(*args, **kwargs):
        return coverage

    called = []

    async def fake_scrapers(*args, **kwargs):
        called.append(kwargs)
        return {
            "keyword": "Lays",
            "results": {"daraz": []},
            "errors": {},
            "statuses": {"daraz": "success"},
        }

    monkeypatch.setattr(main, "search_relevant_products", fake_db)
    monkeypatch.setattr(main, "get_search_coverage", fake_get_coverage)
    monkeypatch.setattr(main, "search_scrapers", fake_scrapers)

    response = await main.search_scraper_products(
        ScraperSearchRequest(keyword="Lays", scrapers=["daraz"]),
        FakeUser(),
        FakeDb(),
    )

    assert not called
    assert response["source"] == "database"
    assert response["missing_scrapers"] == []
    assert response["statuses"]["daraz"] == "success"
    assert response["results"]["daraz"][0]["title"] == "Lay's Stored Chips"


def test_coverage_identity_is_independent_of_category():
    assert main.coverage_identity("iPhone 17 Pro Max", "mobiles", "daraz") == (
        main.coverage_identity("iPhone 17 Pro Max", "groceries", "daraz")
    )


@pytest.mark.asyncio
async def test_category_change_reuses_fresh_database_results(monkeypatch, no_cache):
    db_payload = {
        "daraz": [
            {
                "title": "iPhone 17 Pro Max",
                "brand": "Apple",
                "scraper_name": "daraz",
                "product_url": "https://example.com/iphone",
            }
        ]
    }
    future = datetime.now(timezone.utc) + timedelta(days=1)
    coverage = {
        main.coverage_identity("iPhone 17 Pro Max", "groceries", "daraz"): SimpleNamespace(
            status="success",
            fresh_until=future,
        )
    }

    async def fake_db(*args, **kwargs):
        return db_payload

    async def fake_coverage(*args, **kwargs):
        return coverage

    called = []

    async def fake_scrapers(*args, **kwargs):
        called.append(kwargs)
        return {"keyword": "iPhone", "results": {}, "errors": {}, "statuses": {}}

    monkeypatch.setattr(main, "search_relevant_products", fake_db)
    monkeypatch.setattr(main, "get_search_coverage", fake_coverage)
    monkeypatch.setattr(main, "search_scrapers", fake_scrapers)

    response = await main.search_scraper_products(
        ScraperSearchRequest(
            keyword="iPhone 17 Pro Max",
            scrapers=["daraz"],
            category="mobiles",
        ),
        FakeUser(),
        FakeDb(),
    )

    assert not called
    assert response["category"] == "mobiles"
    assert response["source"] == "database"
    assert response["missing_scrapers"] == []


@pytest.mark.asyncio
async def test_expired_coverage_refreshes_only_expired_scrapers(monkeypatch, no_cache):
    db_payload = {
        "daraz": [
            {
                "title": "Lay's Stored Chips",
                "brand": "Lay's",
                "scraper_name": "daraz",
                "product_url": "https://example.com/stored-lays",
            }
        ],
        "naheed": [
            {
                "title": "Lay's Stored Chips",
                "brand": "Lay's",
                "scraper_name": "naheed",
                "product_url": "https://example.com/naheed-lays",
            }
        ],
    }
    future = datetime.now(timezone.utc) + timedelta(days=1)
    past = datetime.now(timezone.utc) - timedelta(days=1)
    coverage = {
        main.coverage_identity("Lays", "groceries", "daraz"): SimpleNamespace(
            status="success",
            fresh_until=future,
        ),
        main.coverage_identity("Lays", "groceries", "naheed"): SimpleNamespace(
            status="success",
            fresh_until=past,
        ),
    }

    async def fake_db(*args, **kwargs):
        return db_payload

    async def fake_coverage(*args, **kwargs):
        return coverage

    called = []

    async def fake_scrapers(*args, **kwargs):
        called.append(kwargs)
        return {
            "keyword": "Lays",
            "results": {
                "naheed": [
                    {
                        "title": "Lay's Fresh Chips",
                        "price": "PKR 350",
                        "product_url": "https://example.com/fresh-lays",
                    }
                ]
            },
            "errors": {},
            "statuses": {"naheed": "success"},
        }

    async def fake_save(products):
        return {
            "saved": len(products),
            "verified": len(products),
            "failed": [],
            "identities": [],
        }

    async def fake_record_coverage(*args, **kwargs):
        return None

    monkeypatch.setattr(main, "search_relevant_products", fake_db)
    monkeypatch.setattr(main, "get_search_coverage", fake_coverage)
    monkeypatch.setattr(main, "search_scrapers", fake_scrapers)
    monkeypatch.setattr(main, "save_normalized_products", fake_save)
    monkeypatch.setattr(main, "record_search_coverage", fake_record_coverage)

    response = await main.search_scraper_products(
        ScraperSearchRequest(keyword="Lays", scrapers=["daraz", "naheed"]),
        FakeUser(),
        FakeDb(),
    )

    assert called and called[0]["scraper_ids"] == ["naheed"]
    assert response["missing_scrapers"] == ["naheed"]
    assert response["source"] == "mixed"
    titles = [product["title"] for product in response["results"]["daraz"]]
    assert "Lay's Stored Chips" in titles


@pytest.mark.asyncio
async def test_failed_refresh_preserves_existing_valid_results(monkeypatch, no_cache):
    db_payload = {
        "daraz": [
            {
                "title": "Lay's Stored Chips",
                "brand": "Lay's",
                "scraper_name": "daraz",
                "product_url": "https://example.com/stored-lays",
            }
        ]
    }
    past = datetime.now(timezone.utc) - timedelta(days=1)
    coverage = {
        main.coverage_identity("Lays", "groceries", "daraz"): SimpleNamespace(
            status="success",
            fresh_until=past,
        )
    }

    async def fake_db(*args, **kwargs):
        return db_payload

    async def fake_coverage(*args, **kwargs):
        return coverage

    async def fake_scrapers(*args, **kwargs):
        return {
            "keyword": "Lays",
            "results": {"daraz": []},
            "errors": {"daraz": "Timeout while refreshing."},
            "statuses": {"daraz": "timeout"},
        }

    async def fail_save(products):
        raise AssertionError("failed refresh must not replace stored products")

    async def fake_record_coverage(*args, **kwargs):
        return None

    monkeypatch.setattr(main, "search_relevant_products", fake_db)
    monkeypatch.setattr(main, "get_search_coverage", fake_coverage)
    monkeypatch.setattr(main, "search_scrapers", fake_scrapers)
    monkeypatch.setattr(main, "save_normalized_products", fail_save)
    monkeypatch.setattr(main, "record_search_coverage", fake_record_coverage)

    response = await main.search_scraper_products(
        ScraperSearchRequest(keyword="Lays", scrapers=["daraz"]),
        FakeUser(),
        FakeDb(),
    )

    assert response["results"]["daraz"][0]["title"] == "Lay's Stored Chips"
    assert response["statuses"]["daraz"] == "timeout"
    assert response["source"] == "mixed"


@pytest.mark.asyncio
async def test_empty_keyword_is_rejected():
    with pytest.raises(HTTPException) as exc:
        await main.search_scraper_products(
            ScraperSearchRequest(keyword="   ", scrapers=["daraz"]),
            FakeUser(),
            FakeDb(),
        )
    assert exc.value.status_code == 400


@pytest.mark.parametrize(
    ("keyword", "expected"),
    [
        ("Harpic", "groceries"),
        ("Lays", "groceries"),
        ("iPhone 17 Pro Max", "mobiles"),
        ("HP Pavilion Laptop", "laptops"),
        ("Haier Refrigerator", "home_appliances"),
    ],
)
def test_auto_category_detection(keyword, expected):
    assert category_service.detect_category(keyword) == expected


def test_manual_category_overrides_detection():
    category, source = category_service.resolve_category("iPhone 17 Pro Max", "groceries")

    assert category == "groceries"
    assert source == "manual"


def test_applicable_scrapers_only_include_relevant_enabled_marketplaces():
    applicable = category_service.get_applicable_scrapers(
        "mobiles",
        ["daraz", "priceoye", "naheed", "telex"],
        {"daraz", "priceoye", "telex"},
    )

    assert applicable == ["priceoye", "telex", "daraz"]


def test_applicable_scrapers_do_not_fall_back_to_irrelevant_marketplaces():
    applicable = category_service.get_applicable_scrapers(
        "mobiles",
        ["naheed", "metro"],
        {"naheed", "metro"},
    )

    assert applicable == []


@pytest.mark.asyncio
async def test_no_applicable_marketplaces_returns_clear_message(monkeypatch, no_cache):
    called = []

    async def fake_scrapers(*args, **kwargs):
        called.append(kwargs)
        return {"keyword": "iPhone", "results": {}, "errors": {}, "statuses": {}}

    monkeypatch.setattr(main, "search_scrapers", fake_scrapers)

    response = await main.search_scraper_products(
        ScraperSearchRequest(keyword="iPhone", scrapers=["naheed"]),
        FakeUser(),
        FakeDb(),
    )

    assert not called
    assert response["source"] == "none"
    assert response["message"] == "No applicable enabled marketplaces are configured for this category."
