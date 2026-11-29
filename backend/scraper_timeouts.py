from __future__ import annotations

import os

from pathlib import Path

from dotenv import load_dotenv

BACKEND_DIR = Path(__file__).resolve().parent
load_dotenv(BACKEND_DIR / ".env")


def _bounded_int(name: str, default: int, minimum: int, maximum: int) -> int:
    raw = os.getenv(name)
    if raw is None or not str(raw).strip():
        return default
    try:
        return max(minimum, min(int(str(raw).strip()), maximum))
    except ValueError:
        return default


def _bounded_optional_int(name: str, default: int, maximum: int) -> int:
    raw = os.getenv(name)
    if raw is None or not str(raw).strip():
        return default
    try:
        return max(0, min(int(str(raw).strip()), maximum))
    except ValueError:
        return default


def navigation_timeout_ms() -> int:
    return _bounded_int("SCRAPER_NAVIGATION_TIMEOUT_MS", 180000, 5000, 300000)


def http_timeout_ms() -> int:
    return _bounded_int("SCRAPER_HTTP_TIMEOUT_MS", 120000, 5000, 300000)


def scraper_timeout_seconds() -> int:
    return _bounded_optional_int("SCRAPER_TIMEOUT_SECONDS", 0, 3600)


def search_request_timeout_seconds() -> int:
    return _bounded_optional_int("SEARCH_REQUEST_TIMEOUT_SECONDS", 0, 7200)


def max_concurrent_scrapers() -> int:
    return _bounded_int("MAX_CONCURRENT_SCRAPERS", 5, 1, 8)


def scraper_max_retries() -> int:
    return _bounded_int("SCRAPER_MAX_RETRIES", 1, 0, 2)


def search_coverage_ttl_seconds() -> int:
    return _bounded_int("SEARCH_COVERAGE_TTL_SECONDS", 1800, 60, 86400)


def empty_result_ttl_seconds() -> int:
    return _bounded_int("EMPTY_RESULT_TTL_SECONDS", 900, 60, 86400)
