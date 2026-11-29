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
    async def get_cached(*args, **kwargs):
        return None

    async def set_cached(*args, **kwargs):
        return None

    monkeypatch.setattr(main, "get_cached_search", get_cached)
    monkeypatch.setattr(main, "set_cached_search", set_cached)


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
async def test_cache_hit_returns_cached_results_without_scrapers(monkeypatch, no_cache):
    cached_payload = {
        "keyword": "Lays",
        "results": {"daraz": [{"title": "Cached Lay's Chips"}]},
        "errors": {},
        "statuses": {"daraz": "success"},
        "source": "cache",
    }

    async def fake_get(*args, **kwargs):
        return cached_payload

    called = []

    async def fake_scrapers(*args, **kwargs):
        called.append(kwargs)
        return {
            "keyword": "Lays",
            "results": {"daraz": [{"title": "Fresh Lay's Classic Chips"}]},
            "errors": {},
            "statuses": {"daraz": "success"},
        }

    monkeypatch.setattr(main, "get_cached_search", fake_get)
    monkeypatch.setattr(main, "search_relevant_products", fake_no_db_results)
    monkeypatch.setattr(main, "search_scrapers", fake_scrapers)

    response = await main.search_scraper_products(
        ScraperSearchRequest(keyword="Lays", scrapers=["daraz"]),
        FakeUser(),
        FakeDb(),
    )

    assert not called
    assert response["source"] == "cache"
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
