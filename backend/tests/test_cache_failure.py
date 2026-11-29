import asyncio

import pytest

import cache_service as cache


class FailingRedisClient:
    async def get(self, key):
        await asyncio.sleep(1)
        return None

    async def setex(self, key, ttl, value):
        await asyncio.sleep(1)
        return True

    async def delete(self, key):
        await asyncio.sleep(1)
        return True


@pytest.mark.asyncio
async def test_redis_timeout_does_not_block_search(monkeypatch):
    monkeypatch.setattr(cache, "_get_client", lambda: FailingRedisClient())
    monkeypatch.setenv("CACHE_OPERATION_TIMEOUT_SECONDS", "0.01")
    monkeypatch.setenv("REDIS_FAILURE_COOLDOWN_SECONDS", "1")

    hit = await cache.get_cached_search(
        "Lays",
        ["daraz"],
        10,
    )
    assert hit is None

    await cache.set_cached_search(
        "Lays",
        ["daraz"],
        10,
        {
            "keyword": "Lays",
            "results": {
                "daraz": [
                    {
                        "title": "Lay's Classic Chips",
                        "product_url": "https://example.invalid/lays",
                    }
                ]
            },
            "errors": {},
            "statuses": {"daraz": "success"},
        },
    )
