from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import time

from typing import Any

from category_service import normalize_category
from relevance import normalize_query, validate_products

logger = logging.getLogger("prices_indicator.cache")

_repository_version = 0
_client: Any = None
_client_failed = False
_unavailable_until = 0.0
_MISSING = object()

VALID_CACHE_STATUSES = {"success", "empty", "partial", "database"}


def get_repository_version() -> int:
    return _repository_version


def bump_repository_version() -> None:
    global _repository_version
    _repository_version += 1


def _bounded_float(name: str, default: float, minimum: float, maximum: float) -> float:
    raw = os.getenv(name)
    if raw is None or not str(raw).strip():
        return default
    try:
        return max(minimum, min(float(str(raw).strip()), maximum))
    except ValueError:
        return default


def _cache_enabled() -> bool:
    return os.getenv("REDIS_ENABLED", "1").strip().lower() not in {
        "0",
        "false",
        "no",
        "off",
    }


def _connect_timeout() -> float:
    return _bounded_float("REDIS_CONNECT_TIMEOUT_SECONDS", 0.2, 0.05, 2.0)


def _socket_timeout() -> float:
    return _bounded_float("REDIS_SOCKET_TIMEOUT_SECONDS", 0.2, 0.05, 2.0)


def _operation_timeout() -> float:
    return _bounded_float("CACHE_OPERATION_TIMEOUT_SECONDS", 0.5, 0.05, 5.0)


def _failure_cooldown() -> float:
    return _bounded_float("REDIS_FAILURE_COOLDOWN_SECONDS", 30.0, 1.0, 300.0)


def _mark_unavailable(operation: str, exc: BaseException) -> None:
    global _client_failed, _unavailable_until
    _client_failed = True
    _unavailable_until = time.monotonic() + _failure_cooldown()
    logger.warning(
        "Redis %s unavailable; continuing without cache: %s: %s",
        operation,
        type(exc).__name__,
        exc,
    )


def _get_client() -> Any:
    global _client
    if not _cache_enabled():
        return None
    if _client_failed and time.monotonic() < _unavailable_until:
        return None
    if _client is not None:
        return _client

    try:
        from redis.asyncio import Redis

        url = os.getenv("REDIS_URL", "redis://localhost:6379/0")
        _client = Redis.from_url(
            url,
            decode_responses=True,
            socket_connect_timeout=_connect_timeout(),
            socket_timeout=_socket_timeout(),
            retry_on_timeout=False,
            health_check_interval=30,
            max_connections=10,
        )
        return _client
    except Exception as exc:
        _mark_unavailable("client creation", exc)
        return None


async def _safe_cache_call(operation: str, awaitable: Any) -> Any:
    try:
        return await asyncio.wait_for(awaitable, timeout=_operation_timeout())
    except asyncio.TimeoutError as exc:
        _mark_unavailable(operation, exc)
        return _MISSING
    except Exception as exc:
        _mark_unavailable(operation, exc)
        return _MISSING


async def close_cache_client() -> None:
    global _client, _client_failed, _unavailable_until
    client = _client
    _client = None
    _client_failed = False
    _unavailable_until = 0.0
    if client is None:
        return
    try:
        await client.aclose()
    except Exception:
        pass


def build_cache_key(
    keyword: str,
    scraper_ids: list[str],
    limit: int,
    category: str = "general",
    options: dict[str, Any] | None = None,
) -> str:
    payload = {
        "q": normalize_query(keyword),
        "c": normalize_category(category),
        "s": sorted(set(scraper_ids)),
        "l": int(limit),
        "o": options or {},
        "v": get_repository_version(),
    }
    digest = hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    return f"prices:search:v1:{digest}"


def _is_valid_payload(
    payload: Any,
    keyword: str,
    scraper_ids: list[str],
    category: str = "general",
) -> bool:
    if not isinstance(payload, dict):
        return False
    if payload.get("keyword") != keyword:
        return False
    if payload.get("category") != normalize_category(category):
        return False

    results = payload.get("results")
    if not isinstance(results, dict):
        return False
    if not set(results).issubset(set(scraper_ids)):
        return False
    if payload.get("errors"):
        return False

    statuses = payload.get("statuses") or {}
    if isinstance(statuses, dict):
        if any(
            status not in VALID_CACHE_STATUSES
            for status in statuses.values()
        ):
            return False

    tokens = normalize_query(keyword)
    if not tokens:
        return False

    for scraper_id, products in results.items():
        if not isinstance(products, list):
            return False
        relevant, _ = validate_products(keyword, products, scraper_id)
        if len(relevant) != len(products):
            return False
    return True


async def get_cached_search(
    keyword: str,
    scraper_ids: list[str],
    limit: int,
    category: str = "general",
    options: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    client = _get_client()
    if client is None:
        return None

    key = build_cache_key(keyword, scraper_ids, limit, category, options)
    raw = await _safe_cache_call("read", client.get(key))
    if raw is _MISSING or not raw:
        return None

    try:
        payload = json.loads(raw)
    except Exception:
        await _safe_cache_call("delete invalid key", client.delete(key))
        return None

    if not _is_valid_payload(payload, keyword, scraper_ids, category):
        logger.warning("Discarding invalid cached payload for key=%s", key)
        await _safe_cache_call("delete invalid key", client.delete(key))
        return None

    payload["source"] = "cache"
    return payload


async def set_cached_search(
    keyword: str,
    scraper_ids: list[str],
    limit: int,
    payload: dict[str, Any],
    category: str = "general",
    options: dict[str, Any] | None = None,
) -> None:
    client = _get_client()
    if client is None:
        return
    if not _is_valid_payload(payload, keyword, scraper_ids, category):
        return

    ttl = int(os.getenv("SEARCH_CACHE_TTL_SECONDS", "300") or 300)
    ttl = max(30, min(ttl, 3600))
    key = build_cache_key(keyword, scraper_ids, limit, category, options)
    cache_payload = dict(payload)
    cache_payload.pop("source", None)

    try:
        serialized = json.dumps(cache_payload, default=str)
    except Exception:
        return

    await _safe_cache_call("write", client.setex(key, ttl, serialized))
