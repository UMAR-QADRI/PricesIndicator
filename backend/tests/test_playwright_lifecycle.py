import asyncio
import types

import pytest

import scraper_registry as registry


class FakeContext:
    async def set_default_navigation_timeout(self, value):
        self.navigation_timeout = value

    async def set_default_timeout(self, value):
        self.default_timeout = value


class FakeBrowser:
    def __init__(self):
        self.connected = True

    def is_connected(self):
        return self.connected


class FakeLifespan:
    def __init__(self, state):
        self.state = state
        self.starts = 0
        self.exits = 0

    async def __aenter__(self):
        self.starts += 1
        browser = FakeBrowser()
        self.state.update(
            playwright=object(),
            browser=browser,
            context=FakeContext(),
        )
        return self

    async def __aexit__(self, exc_type, exc, tb):
        self.exits += 1
        for key in ("playwright", "browser", "context"):
            self.state.pop(key, None)


def setup_fake_module(monkeypatch, scraper_id="fake", result=None, failure=None):
    state = {}
    lifespan = FakeLifespan(state)
    calls = {"count": 0}

    async def search_products(keyword, limit):
        calls["count"] += 1
        if failure is not None and calls["count"] == 1:
            raise failure
        return result if result is not None else []

    module = types.SimpleNamespace(
        __name__=f"fake_module_{scraper_id}",
        STATE=state,
        lifespan=lambda app: lifespan,
        search_products=search_products,
        MAX_BROWSER_PAGES=2,
        MAX_HTTP=2,
    )
    definition = registry.ScraperDefinition(
        id=scraper_id,
        name=scraper_id.title(),
        module=module.__name__,
        function="search_products",
        is_async=True,
    )
    loaded = registry.LoadedScraper(
        definition=definition,
        callable=search_products,
        module=module,
    )
    monkeypatch.setattr(registry, "_loaded", {scraper_id: loaded})
    monkeypatch.setattr(registry, "_enabled", {scraper_id: True})
    monkeypatch.setattr(registry, "_initialized", True)
    monkeypatch.setattr(registry, "_runtimes", {})
    monkeypatch.setattr(registry, "_scraper_locks", {})
    return lifespan, calls, state


@pytest.mark.asyncio
async def test_playwright_runtime_is_reused_then_closed(monkeypatch):
    lifespan, _, state = setup_fake_module(
        monkeypatch,
        result=[{"title": "Lay's Classic Chips"}],
    )

    first = await registry.search_scrapers("Lays", ["fake"], 2)
    second = await registry.search_scrapers("Lays", ["fake"], 2)
    await registry.close_scraper_runtimes()

    assert first["statuses"]["fake"] == "success"
    assert second["statuses"]["fake"] == "success"
    assert lifespan.starts == 1
    assert lifespan.exits == 1
    assert all(
        key not in state for key in ("playwright", "browser", "context", "session")
    )


@pytest.mark.asyncio
async def test_disconnected_browser_is_recovered(monkeypatch):
    lifespan, _, state = setup_fake_module(
        monkeypatch,
        result=[{"title": "Lay's Wavy BBQ Chips"}],
    )

    await registry.search_scrapers("Lays", ["fake"], 2)
    state["browser"].connected = False
    response = await registry.search_scrapers("Lays", ["fake"], 2)
    await registry.close_scraper_runtimes()

    assert response["statuses"]["fake"] == "success"
    assert lifespan.starts == 2
    assert lifespan.exits == 2


@pytest.mark.asyncio
async def test_empty_scraper_has_empty_status(monkeypatch):
    setup_fake_module(monkeypatch, result=[])

    response = await registry.search_scrapers("Lays", ["fake"], 2)
    await registry.close_scraper_runtimes()

    assert response["statuses"]["fake"] == "empty"
    assert response["results"]["fake"] == []
    assert "fake" not in response["errors"]


@pytest.mark.asyncio
async def test_transient_playwright_error_is_retried_as_partial(monkeypatch):
    lifespan, calls, _ = setup_fake_module(
        monkeypatch,
        result=[{"title": "Lay's Masala Chips"}],
        failure=AttributeError(
            "BrowserContext.new_page: 'NoneType' object has no attribute 'send'"
        ),
    )
    monkeypatch.setattr(registry, "SCRAPER_MAX_RETRIES", 1)

    response = await registry.search_scrapers("Lays", ["fake"], 2)
    await registry.close_scraper_runtimes()

    assert calls["count"] == 2
    assert response["statuses"]["fake"] == "partial"
    assert response["results"]["fake"][0]["title"] == "Lay's Masala Chips"
    assert lifespan.starts == 2


@pytest.mark.asyncio
async def test_overall_request_deadline_marks_pending_scraper_timeout(monkeypatch):
    setup_fake_module(monkeypatch, result=[])

    async def slow_execute(scraper, keyword, limit):
        await asyncio.sleep(0.5)
        return [{"title": "Lay's Classic Chips"}]

    monkeypatch.setattr(registry, "_execute_scraper", slow_execute)
    monkeypatch.setattr(registry, "SEARCH_REQUEST_TIMEOUT_SECONDS", 0.01)
    monkeypatch.setattr(registry, "SCRAPER_TIMEOUT_SECONDS", 5)

    response = await registry.search_scrapers("Lays", ["fake"], 2)

    assert response["statuses"]["fake"] == "timeout"
    assert "overall search deadline" in response["errors"]["fake"]
