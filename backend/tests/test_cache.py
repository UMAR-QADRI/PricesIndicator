import pytest

import cache_service


class FakeRedis:
    def __init__(self):
        self.store = {}
        self.deleted = []

    async def get(self, key):
        return self.store.get(key)

    async def setex(self, key, ttl, value):
        self.store[key] = value

    async def delete(self, key):
        self.deleted.append(key)
        self.store.pop(key, None)


@pytest.fixture()
def fake_redis(monkeypatch):
    client = FakeRedis()
    monkeypatch.setattr(cache_service, "_client", client)
    monkeypatch.setattr(cache_service, "_client_failed", False)
    return client


def payload(keyword="Lays", products=None, results=None):
    return {
        "keyword": keyword,
        "category": "general",
        "results": results or {
            "daraz": products
            if products is not None
            else [{"title": "Lay's Classic Chips"}]
        },
        "errors": {},
        "statuses": {"daraz": "success"},
    }


@pytest.mark.asyncio
async def test_cache_hit_and_miss(fake_redis):
    assert await cache_service.get_cached_search("Lays", ["daraz"], 10) is None

    await cache_service.set_cached_search("Lays", ["daraz"], 10, payload())
    cached = await cache_service.get_cached_search("Lays", ["daraz"], 10)

    assert cached is not None
    assert cached["source"] == "cache"
    assert cached["results"]["daraz"][0]["title"] == "Lay's Classic Chips"


@pytest.mark.asyncio
async def test_different_keywords_and_selectors_have_different_keys():
    first = cache_service.build_cache_key("Lays", ["daraz"], 10)
    second = cache_service.build_cache_key("iPhone", ["daraz"], 10)
    other_scraper = cache_service.build_cache_key("Lays", ["priceoye"], 10)
    normalized = cache_service.build_cache_key("Lay's", ["daraz"], 10)
    other_category = cache_service.build_cache_key("Lays", ["daraz"], 10, "groceries")

    assert first != second
    assert first != other_scraper
    assert first != other_category
    assert first == normalized


@pytest.mark.asyncio
async def test_invalid_results_are_not_cached(fake_redis):
    invalid = payload(products=[{"title": "iPhone 17 Pro Max"}])

    await cache_service.set_cached_search("Lays", ["daraz"], 10, invalid)

    assert fake_redis.store == {}


@pytest.mark.asyncio
async def test_invalid_cached_payload_is_discarded(fake_redis):
    key = cache_service.build_cache_key("Lays", ["daraz"], 10)
    import json

    fake_redis.store[key] = json.dumps(payload(products=[{"title": "iPhone"}]))

    result = await cache_service.get_cached_search("Lays", ["daraz"], 10)

    assert result is None
    assert key in fake_redis.deleted
