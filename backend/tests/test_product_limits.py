import json

import httpx
import pytest

import main
import scraper_registry as registry


@pytest.fixture
def settings(monkeypatch, tmp_path):
    registry.initialize_registry()
    path = tmp_path / "scraper_settings.json"
    monkeypatch.setattr(registry, "SETTINGS_PATH", path)
    for key in ("_product_limits", "_enabled", "_cache_days"):
        monkeypatch.setattr(registry, key, {})
    definitions = [item.definition for item in registry._loaded.values()]
    registry._load_settings_locked(definitions)
    return definitions, path


@pytest.mark.asyncio
async def test_all_market_limits(settings, monkeypatch):
    definitions, path = settings
    assert len(definitions) == 11
    assert all(row["product_limit"] == 10 for row in registry.get_scrapers())
    expected = {item.id: i + 5 for i, item in enumerate(definitions)}
    for key, value in expected.items():
        registry.update_scraper_settings(key, product_limit=value)
    registry._product_limits.clear()
    registry._load_settings_locked(definitions)
    assert {row["id"]: row["product_limit"] for row in registry.get_scrapers()} == expected
    seen = {}

    async def execute(scraper, keyword, limit):
        args, kwargs = registry._build_call_args(scraper, keyword, limit)
        bound = scraper.signature.bind(*args, **kwargs)
        seen[scraper.definition.id] = bound.arguments["limit"]
        return []

    monkeypatch.setattr(registry, "_execute_scraper", execute)
    await registry.search_scrapers("tea", list(expected))
    assert seen == expected
    seen.clear()
    registry.set_scraper_enabled("daraz", False)
    result = await registry.search_scrapers("tea", list(expected), 2)
    assert seen == {key: 2 for key in expected if key != "daraz"}
    assert result["statuses"]["daraz"] == "disabled"
    assert json.loads(path.read_text())["product_limits"] == expected


@pytest.mark.asyncio
async def test_limit_api(settings, monkeypatch):
    url = "/api/admin/scrapers/daraz"
    overrides = main.app.dependency_overrides
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app),
                                 base_url="http://test") as client:
        assert (await client.patch(url, json={"product_limit": 3})).status_code == 401
        monkeypatch.setitem(overrides, main.get_admin_user, lambda: object())
        for bad in [0, -1, 101, 1.5, True, "10", "bad"]:
            assert (await client.patch(url, json={"product_limit": bad})).status_code == 422
        assert (await client.patch(url, json={"product_limit": None})).status_code == 400
        for value in [1, 100, 18]:
            response = await client.patch(url, json={"product_limit": value})
            assert response.status_code == 200
            assert response.json()["product_limit"] == value
        assert (await client.patch(url, json={"cache_days": 7})).json()["product_limit"] == 18


def test_limit_rollback(settings, monkeypatch):
    def fail():
        raise OSError
    monkeypatch.setattr(registry, "_save_settings_locked", fail)
    with pytest.raises(OSError):
        registry.update_scraper_settings("daraz", product_limit=8)
    assert registry._product_limits["daraz"] == 10



def test_restart(settings):
    import subprocess
    import sys

    _, path = settings
    registry.update_scraper_settings("daraz", product_limit=23, cache_days=4)
    registry.update_scraper_settings("naheed", product_limit=6, enabled=False)
    program = """
import sys
from pathlib import Path
import scraper_registry as registry
registry.SETTINGS_PATH = Path(sys.argv[1])
rows = {row["id"]: row for row in registry.get_scrapers()}
assert rows["daraz"]["product_limit"] == 23
assert rows["daraz"]["cache_days"] == 4
assert rows["naheed"]["product_limit"] == 6
assert not rows["naheed"]["enabled"]
assert rows["mega"]["product_limit"] == 10
"""
    subprocess.run([sys.executable, "-B", "-c", program, str(path)], check=True, timeout=45)


def test_registry_listing_matches_settings_response(settings):
    definitions, _ = settings
    before = {row["id"]: row for row in registry.get_scrapers()}
    for definition in definitions:
        updated = registry.update_scraper_settings(
            definition.id, enabled=False, cache_days=3, product_limit=7
        )
        expected = {**before[definition.id], "enabled": False, "cache_days": 3, "product_limit": 7}
        assert updated == expected
        assert next(row for row in registry.get_scrapers() if row["id"] == definition.id) == expected
        assert before[definition.id]["enabled"] is True
