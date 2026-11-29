import asyncio

import pytest

import scraper_registry as registry


class FakeModule:
    pass


def setup_scrapers(monkeypatch, ids):
    loaded = {}
    for scraper_id in ids:
        definition = registry.ScraperDefinition(
            id=scraper_id,
            name=scraper_id.title(),
            module=scraper_id,
            function="search_products",
            is_async=False,
        )
        loaded[scraper_id] = registry.LoadedScraper(
            definition=definition,
            callable=lambda **kwargs: None,
            module=FakeModule(),
        )
    monkeypatch.setattr(registry, "_loaded", loaded)
    monkeypatch.setattr(registry, "_enabled", {scraper_id: True for scraper_id in ids})
    monkeypatch.setattr(registry, "_initialized", True)
    return loaded


@pytest.mark.asyncio
async def test_all_selected_scrapers_run_concurrently(monkeypatch):
    ids = ["a", "b", "c", "d", "e"]
    setup_scrapers(monkeypatch, ids)
    active = 0
    peak = 0

    async def fake_execute(scraper, keyword, limit):
        nonlocal active, peak
        active += 1
        peak = max(peak, active)
        await asyncio.sleep(0.02)
        active -= 1
        return [{"title": f"Lay's Classic Chips from {scraper.definition.id}"}]

    monkeypatch.setattr(registry, "_execute_scraper", fake_execute)
    monkeypatch.setattr(registry, "MAX_CONCURRENT_SCRAPERS", 5)

    response = await registry.search_scrapers("Lays", ids + ["a"], 10)

    assert set(response["results"]) == set(ids)
    assert all(response["statuses"][scraper_id] == "success" for scraper_id in ids)
    assert peak > 1


@pytest.mark.asyncio
async def test_one_failure_does_not_break_others(monkeypatch):
    ids = ["daraz", "priceoye"]
    setup_scrapers(monkeypatch, ids)

    async def fake_execute(scraper, keyword, limit):
        if scraper.definition.id == "daraz":
            raise RuntimeError("boom")
        return [{"title": "Lay's Salted Chips"}]

    monkeypatch.setattr(registry, "_execute_scraper", fake_execute)

    response = await registry.search_scrapers("Lays", ids, 10)

    assert response["statuses"]["daraz"] == "error"
    assert response["results"]["daraz"] == []
    assert response["statuses"]["priceoye"] == "success"
    assert response["results"]["priceoye"][0]["title"] == "Lay's Salted Chips"
    assert "daraz" in response["errors"]


@pytest.mark.asyncio
async def test_timeout_is_reported_per_scraper(monkeypatch):
    ids = ["slow", "fast"]
    setup_scrapers(monkeypatch, ids)
    monkeypatch.setattr(registry, "SCRAPER_TIMEOUT_SECONDS", 0.02)

    async def fake_execute(scraper, keyword, limit):
        if scraper.definition.id == "slow":
            await asyncio.sleep(0.2)
        return [{"title": "Lay's Classic Chips"}]

    monkeypatch.setattr(registry, "_execute_scraper", fake_execute)

    response = await registry.search_scrapers("Lays", ids, 10)

    assert response["statuses"]["slow"] == "timeout"
    assert response["results"]["slow"] == []
    assert response["statuses"]["fast"] == "success"
    assert "too long" in response["errors"]["slow"]


def test_initialization_traceback_is_preserved():
    traceback_text = (
        "Browser runtime initialization failed for daraz: KeyError: 'context'\n"
        "Traceback (most recent call last):\n"
        "  File \"Webscrappers/daraz.py\", line 10, in lifespan\n"
        "    raise KeyError('context')\n"
        "KeyError: 'context'"
    )

    message = registry._scraper_error_message(RuntimeError(traceback_text))

    assert message == traceback_text
