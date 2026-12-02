import json
from datetime import datetime, timezone

import pytest

import scraper_registry as registry
from analytics_service import record_scraper_executions, scraper_usage_stats
from models import ScraperExecution
from product_repository import record_search_coverage


class FakeModule:
    pass


class CoverageResult:
    def scalar_one_or_none(self):
        return None


class FakeSession:
    def __init__(self):
        self.added = []
        self.commits = 0

    async def execute(self, statement):
        return CoverageResult()

    def add(self, item):
        self.added.append(item)

    async def commit(self):
        self.commits += 1


class UsageResult:
    def __init__(self, rows):
        self.rows = rows

    def all(self):
        return self.rows


class UsageSession:
    def __init__(self, rows):
        self.rows = rows

    async def execute(self, statement):
        return UsageResult(self.rows)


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
    monkeypatch.setattr(
        registry, "_enabled", {scraper_id: True for scraper_id in ids}
    )
    monkeypatch.setattr(
        registry, "_cache_days", {scraper_id: 15 for scraper_id in ids}
    )
    monkeypatch.setattr(registry, "_initialized", True)
    return loaded


@pytest.mark.asyncio
async def test_coverage_uses_each_scraper_cache_duration(monkeypatch):
    session = FakeSession()
    before = datetime.now(timezone.utc)

    await record_search_coverage(
        session,
        "Lays",
        "groceries",
        {"daraz": "success", "priceoye": "empty", "telex": "error"},
        {"daraz": 3, "priceoye": 0, "telex": 0},
        {"daraz": 15, "priceoye": 2, "telex": 15},
    )

    by_scraper = {
        record.scraper_name: record
        for record in session.added
        if hasattr(record, "scraper_name")
    }

    daraz_days = (by_scraper["daraz"].fresh_until - before).total_seconds() / 86400
    priceoye_days = (
        by_scraper["priceoye"].fresh_until - before
    ).total_seconds() / 86400

    assert 14.99 < daraz_days < 15.01
    assert 1.99 < priceoye_days < 2.01
    assert by_scraper["telex"].fresh_until is None
    assert session.commits == 1


def test_registry_persists_per_scraper_cache_days(monkeypatch, tmp_path):
    setup_scrapers(monkeypatch, ["daraz"])
    settings_path = tmp_path / "scraper_settings.json"
    monkeypatch.setattr(registry, "SETTINGS_PATH", settings_path)

    updated = registry.set_scraper_cache_days("daraz", 30)

    assert updated["cache_days"] == 30
    payload = json.loads(settings_path.read_text(encoding="utf-8"))
    assert payload["cache_days"]["daraz"] == 30
    assert registry.get_scrapers()[0]["cache_days"] == 30


@pytest.mark.asyncio
async def test_scraper_execution_analytics_only_records_given_runs():
    session = FakeSession()

    await record_scraper_executions(
        session,
        10,
        {"daraz": "success", "priceoye": "timeout"},
        {"daraz": 4, "priceoye": 0},
        {"daraz": 1.25, "priceoye": 30.0},
    )

    executions = [
        item for item in session.added if isinstance(item, ScraperExecution)
    ]

    assert len(executions) == 2
    assert {item.scraper_name for item in executions} == {"daraz", "priceoye"}
    assert next(item for item in executions if item.scraper_name == "daraz").product_count == 4
    assert session.commits == 1


@pytest.mark.asyncio
async def test_scraper_usage_tracks_failures_and_empty_results_separately():
    last_success = datetime(2026, 1, 1, tzinfo=timezone.utc)
    session = UsageSession(
        [("daraz", 5, 3, 1, 1, last_success)]
    )

    stats = await scraper_usage_stats(session, 30)

    assert stats["daraz"] == {
        "execution_count": 5,
        "success_count": 3,
        "failed_count": 1,
        "empty_count": 1,
        "last_success_at": last_success,
    }
