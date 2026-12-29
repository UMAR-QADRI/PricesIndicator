from __future__ import annotations

import asyncio
import importlib
import inspect
import json
import logging
import sys
import threading
import time
import traceback
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from fastapi import HTTPException
from fastapi.params import Param
from starlette.concurrency import run_in_threadpool

from scraper_timeouts import (
    http_timeout_ms,
    max_concurrent_scrapers,
    navigation_timeout_ms,
    scraper_max_retries,
    scraper_timeout_seconds,
    search_request_timeout_seconds,
)

if sys.platform == "win32" and hasattr(asyncio, "WindowsProactorEventLoopPolicy"):
    asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())

BACKEND_DIR = Path(__file__).resolve().parent
WEBSCRAPERS_DIR = BACKEND_DIR / "Webscrappers"
SETTINGS_PATH = BACKEND_DIR / "scraper_settings.json"

DEFAULT_LIMIT = 10
MAX_LIMIT = 10  # Legacy client request bound
MAX_PRODUCT_LIMIT = 100  # All eleven adapter signatures support 1..100
DEFAULT_CACHE_DAYS = 15
MAX_CACHE_DAYS = 3650
MAX_CONCURRENT_SCRAPERS = max_concurrent_scrapers()
SCRAPER_TIMEOUT_SECONDS = scraper_timeout_seconds()
SEARCH_REQUEST_TIMEOUT_SECONDS = search_request_timeout_seconds()
SCRAPER_NAVIGATION_TIMEOUT_MS = navigation_timeout_ms()
SCRAPER_HTTP_TIMEOUT_MS = http_timeout_ms()
SCRAPER_MAX_RETRIES = scraper_max_retries()

TRANSIENT_ERROR_MARKERS = (
    "timeout",
    "timed out",
    "noneType",
    "object has no attribute",
    "event loop is closed",
    "connection closed",
    "closed pipe",
    "disconnected",
    "temporarily",
    "502",
    "503",
    "504",
)

logger = logging.getLogger("prices_indicator.scrapers")

KNOWN_SCRAPERS: dict[str, dict[str, str]] = {
    "alfatah": {"name": "Al-Fatah"},
    "chasevalue": {"name": "Chase Value"},
    "daraz": {"name": "Daraz"},
    "dwatson": {"name": "D.Watson"},
    "mega": {"name": "Mega.pk"},
    "metro": {"name": "Metro Online"},
    "naheed": {"name": "Naheed.pk"},
    "priceoye": {"name": "PriceOye"},
    "shopive": {"name": "Shophive"},
    "shopon": {"name": "Shopon.pk"},
    "telex": {"name": "Telex.pk"},
}

SKIP_MODULES = {"__init__"}


@dataclass(frozen=True)
class ScraperDefinition:
    id: str
    name: str
    module: str
    function: str
    is_async: bool
    call_style: str = "keyword_limit"


class _DualSemaphore:
    def __init__(self, value: int):
        self._value = max(1, int(value))
        self._sync = threading.Semaphore(self._value)
        self._async = None
        self._async_loop = None

    def _get_async(self):
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            loop = None
        if self._async is None or self._async_loop is not loop:
            self._async = asyncio.Semaphore(self._value)
            self._async_loop = loop
        return self._async

    def __enter__(self):
        self._sync.acquire()
        return self

    def __exit__(self, exc_type, exc, tb):
        self._sync.release()

    async def __aenter__(self):
        await self._get_async().acquire()
        return self

    async def __aexit__(self, exc_type, exc, tb):
        self._get_async().release()


@dataclass
class LoadedScraper:
    definition: ScraperDefinition
    callable: Callable[..., Any] | None = None
    load_error: str | None = None
    module: Any = None
    signature: inspect.Signature | None = None


_initialized = False
_init_lock = threading.Lock()
_settings_lock = threading.Lock()
_state_lock = threading.Lock()
_loaded: dict[str, LoadedScraper] = {}
_enabled: dict[str, bool] = {}
_cache_days: dict[str, int] = {}
_product_limits: dict[str, int] = {}
_module_state_ready: set[str] = set()


@dataclass
class ModuleRuntime:
    module_name: str
    context_manager: Any
    loop: asyncio.AbstractEventLoop
    healthy: bool = True


_runtimes: dict[str, ModuleRuntime] = {}
_scraper_locks: dict[str, asyncio.Lock] = {}
_playwright_loop: asyncio.AbstractEventLoop | None = None
_playwright_thread: threading.Thread | None = None
_playwright_loop_lock = threading.Lock()


def _new_subprocess_capable_loop() -> asyncio.AbstractEventLoop:
    if sys.platform == "win32" and hasattr(asyncio, "WindowsProactorEventLoopPolicy"):
        return asyncio.WindowsProactorEventLoopPolicy().new_event_loop()
    return asyncio.new_event_loop()


def _playwright_loop_runner(loop: asyncio.AbstractEventLoop) -> None:
    asyncio.set_event_loop(loop)
    loop.run_forever()


def _ensure_playwright_loop() -> asyncio.AbstractEventLoop:
    global _playwright_loop, _playwright_thread

    with _playwright_loop_lock:
        if _playwright_loop is not None and _playwright_loop.is_running():
            return _playwright_loop

        loop = _new_subprocess_capable_loop()
        thread = threading.Thread(
            target=_playwright_loop_runner,
            args=(loop,),
            name="prices-indicator-playwright",
            daemon=True,
        )
        _playwright_loop = loop
        _playwright_thread = thread
        thread.start()

        deadline = time.monotonic() + 10
        while not loop.is_running():
            if not thread.is_alive():
                raise RuntimeError("Playwright runtime loop exited during startup.")
            if time.monotonic() >= deadline:
                raise RuntimeError("Playwright runtime loop did not start in time.")
            time.sleep(0.01)

        logger.info(
            "playwright_runtime_loop_started loop=%s subprocess_support=%s",
            type(loop).__name__,
            not sys.platform == "win32" or isinstance(loop, asyncio.ProactorEventLoop),
        )
        return loop


async def _await_on_playwright_loop(factory: Callable[[], Any]) -> Any:
    loop = _ensure_playwright_loop()
    future = asyncio.run_coroutine_threadsafe(factory(), loop)
    return await asyncio.wrap_future(future)


def initialize_registry() -> None:
    global _initialized

    with _init_lock:
        if _initialized:
            return

        definitions = _available_definitions()
        with _settings_lock:
            _enabled.clear()
            _cache_days.clear()
            _product_limits.clear()
            _load_settings_locked(definitions)

        for definition in definitions:
            _loaded[definition.id] = _load_scraper(definition)

        _initialized = True


def get_scrapers() -> list[dict[str, Any]]:
    initialize_registry()

    with _settings_lock:
        enabled = dict(_enabled)
        cache_days = dict(_cache_days)
        limits = dict(_product_limits)

    return [
        {
            "id": scraper.definition.id,
            "name": scraper.definition.name,
            "enabled": enabled.get(scraper.definition.id, True),
            "available": scraper.callable is not None,
            "product_limit": limits.get(scraper.definition.id, DEFAULT_LIMIT),
            "cache_days": cache_days.get(
                scraper.definition.id, DEFAULT_CACHE_DAYS
            ),
        }
        for scraper in _loaded.values()
    ]


def _normalize_cache_days(value: Any) -> int:
    try:
        days = int(value)
    except (TypeError, ValueError):
        return DEFAULT_CACHE_DAYS
    return max(1, min(days, MAX_CACHE_DAYS))


def _scraper_info(scraper: LoadedScraper) -> dict[str, Any]:
    return {
        "id": scraper.definition.id,
        "name": scraper.definition.name,
        "enabled": _enabled.get(scraper.definition.id, True),
        "available": scraper.callable is not None,
        "product_limit": _product_limits.get(scraper.definition.id, DEFAULT_LIMIT),
        "cache_days": _cache_days.get(
            scraper.definition.id, DEFAULT_CACHE_DAYS
        ),
    }


def update_scraper_settings(
    scraper_id: str,
    enabled: bool | None = None,
    cache_days: int | None = None,
    product_limit: int | None = None,
) -> dict[str, Any]:
    initialize_registry()

    if scraper_id not in _loaded:
        raise KeyError(scraper_id)

    with _settings_lock:
        if product_limit is not None and not _valid_limit(product_limit):
            raise ValueError("Invalid product limit")
        previous_limit = _product_limits.get(scraper_id, DEFAULT_LIMIT)
        if product_limit is not None:
            _product_limits[scraper_id] = product_limit
        previous_enabled = _enabled.get(scraper_id, True)
        previous_cache_days = _cache_days.get(scraper_id, DEFAULT_CACHE_DAYS)

        if enabled is not None:
            _enabled[scraper_id] = enabled
        if cache_days is not None:
            _cache_days[scraper_id] = _normalize_cache_days(cache_days)

        try:
            _save_settings_locked()
        except Exception:
            _product_limits[scraper_id] = previous_limit
            _enabled[scraper_id] = previous_enabled
            _cache_days[scraper_id] = previous_cache_days
            raise

    try:
        from cache_service import bump_repository_version

        bump_repository_version()
    except Exception:
        pass

    return _scraper_info(_loaded[scraper_id])


def set_scraper_enabled(scraper_id: str, enabled: bool) -> dict[str, Any]:
    return update_scraper_settings(scraper_id, enabled=enabled)


def set_scraper_cache_days(scraper_id: str, cache_days: int) -> dict[str, Any]:
    return update_scraper_settings(scraper_id, cache_days=cache_days)


_inflight: dict[tuple, asyncio.Task] = {}


async def search_scrapers(
    keyword: str, scraper_ids: list[str], limit: int = DEFAULT_LIMIT,
) -> dict[str, Any]:
    """Share only identical active searches on this loop. Never cache completed jobs."""
    from copy import deepcopy

    loop = asyncio.get_running_loop()
    initialize_registry()
    selected = tuple(dict.fromkeys(scraper_ids))
    with _settings_lock:
        enabled = tuple(_enabled.get(source, True) for source in selected)
        limits = {source: effective_limit(_product_limits.get(source, DEFAULT_LIMIT),
                                          max(1, min(limit, MAX_LIMIT))) for source in selected}
    key = (loop, keyword.strip(), selected, enabled, tuple(limits.values()))
    task = _inflight.get(key)
    if task is None or task.done():
        task = loop.create_task(_search_once(keyword, scraper_ids, limits))
        _inflight[key] = task

        def finished(done):
            if _inflight.get(key) is done:
                _inflight.pop(key)
            if not done.cancelled():
                done.exception()

        task.add_done_callback(finished)
    return deepcopy(await asyncio.shield(task))


async def _search_once(
    keyword: str,
    scraper_ids: list[str],
    limits: dict[str, int],
) -> dict[str, Any]:
    initialize_registry()

    keyword = keyword.strip()
    selected = list(dict.fromkeys(scraper_ids))

    with _settings_lock:
        enabled = dict(_enabled)

    runnable: list[LoadedScraper] = []
    results: dict[str, list[Any]] = {}
    errors: dict[str, str] = {}
    statuses: dict[str, str] = {}
    durations: dict[str, float] = {}

    for scraper_id in selected:
        scraper = _loaded.get(scraper_id)
        results[scraper_id] = []

        if scraper is None:
            errors[scraper_id] = "Unknown scraper."
            statuses[scraper_id] = "unavailable"
            continue

        if not enabled.get(scraper_id, True):
            errors[scraper_id] = "This scraper is disabled by the administrator."
            statuses[scraper_id] = "disabled"
            continue

        if scraper.callable is None:
            errors[scraper_id] = "This scraper is currently unavailable."
            statuses[scraper_id] = "unavailable"
            continue

        statuses[scraper_id] = "pending"
        runnable.append(scraper)

    semaphore = asyncio.Semaphore(MAX_CONCURRENT_SCRAPERS)

    async def run_scraper(
        scraper: LoadedScraper,
    ) -> tuple[str, list[Any] | None, str | None, str, float]:
        scraper_id = scraper.definition.id
        limit = limits[scraper_id]
        scraper_lock = _get_scraper_lock(scraper_id)

        async with scraper_lock:
            async with semaphore:
                with _settings_lock:
                    is_enabled = _enabled.get(scraper_id, True)

                if not is_enabled:
                    return (
                        scraper_id,
                        None,
                        "This scraper is disabled by the administrator.",
                        "disabled",
                        0.0,
                    )

                started_at = datetime.now(timezone.utc).isoformat()
                started = time.monotonic()
                logger.info(
                    "scraper_start scraper=%s keyword=%r function=%s limit=%s start=%s",
                    scraper_id,
                    keyword,
                    scraper.definition.function,
                    limit,
                    started_at,
                )

                try:
                    products, retried = await _run_scraper_with_retry(
                        scraper, keyword, limit
                    )
                    products = products[:limit]
                    status_value = (
                        "partial"
                        if retried
                        else "success" if products else "empty"
                    )
                    elapsed = time.monotonic() - started
                    logger.info(
                        "scraper_finish scraper=%s keyword=%r status=%s "
                        "normalized_products=%s duration=%.3fs end=%s",
                        scraper_id,
                        keyword,
                        status_value,
                        len(products),
                        elapsed,
                        datetime.now(timezone.utc).isoformat(),
                    )
                    if retried:
                        return scraper_id, products, None, "partial", elapsed
                    return scraper_id, products, None, (
                        "success" if products else "empty"
                    ), elapsed
                except asyncio.TimeoutError:
                    elapsed = time.monotonic() - started
                    logger.exception(
                        "scraper_finish scraper=%s keyword=%r status=timeout "
                        "duration=%.3fs end=%s",
                        scraper_id,
                        keyword,
                        elapsed,
                        datetime.now(timezone.utc).isoformat(),
                    )
                    return (
                        scraper_id,
                        None,
                        "This scraper took too long to respond.",
                        "timeout",
                        elapsed,
                    )
                except Exception as exc:
                    elapsed = time.monotonic() - started
                    logger.exception(
                        "scraper_finish scraper=%s keyword=%r status=error "
                        "exception_type=%s duration=%.3fs end=%s",
                        scraper_id,
                        keyword,
                        type(exc).__name__,
                        elapsed,
                        datetime.now(timezone.utc).isoformat(),
                    )
                    return scraper_id, None, _scraper_error_message(exc), "error", elapsed

    tasks: dict[asyncio.Task[Any], str] = {
        asyncio.create_task(run_scraper(scraper)): scraper.definition.id
        for scraper in runnable
    }

    if tasks:
        wait_kwargs: dict[str, Any] = {"return_when": asyncio.ALL_COMPLETED}
        if SEARCH_REQUEST_TIMEOUT_SECONDS > 0:
            wait_kwargs["timeout"] = SEARCH_REQUEST_TIMEOUT_SECONDS
        done, pending = await asyncio.wait(tasks, **wait_kwargs)
    else:
        done, pending = set(), set()

    for task in pending:
        scraper_id = tasks[task]
        task.cancel()
        statuses[scraper_id] = "timeout"
        errors[scraper_id] = "The overall search deadline was reached."
        results[scraper_id] = []
        durations[scraper_id] = 0.0

    if pending:
        await asyncio.gather(*pending, return_exceptions=True)

    for task in done:
        scraper_id = tasks[task]
        try:
            outcome = task.result()
        except BaseException as exc:
            logger.warning("Unexpected scraper task failure for %s: %s", scraper_id, exc)
            statuses[scraper_id] = "error"
            errors[scraper_id] = _scraper_error_message(exc)
            continue

        _, products, error, status_value, elapsed = outcome
        results[scraper_id] = products or []
        statuses[scraper_id] = status_value
        durations[scraper_id] = elapsed
        if error is not None:
            errors[scraper_id] = error

    return {
        "keyword": keyword,
        "results": results,
        "errors": errors,
        "statuses": statuses,
        "durations": durations,
    }


def _available_definitions() -> list[ScraperDefinition]:
    definitions: list[ScraperDefinition] = []
    seen: set[str] = set()

    for module_name, meta in KNOWN_SCRAPERS.items():
        path = WEBSCRAPERS_DIR / f"{module_name}.py"
        if not path.is_file():
            continue
        definitions.append(
            ScraperDefinition(
                id=module_name,
                name=meta["name"],
                module=module_name,
                function="search_products",
                is_async=False,
            )
        )
        seen.add(module_name)

    if WEBSCRAPERS_DIR.is_dir():
        for path in sorted(WEBSCRAPERS_DIR.glob("*.py")):
            module_name = path.stem
            if module_name in seen or module_name in SKIP_MODULES or module_name.startswith("_"):
                continue
            definitions.append(
                ScraperDefinition(
                    id=module_name,
                    name=_display_name(module_name),
                    module=module_name,
                    function="search_products",
                    is_async=False,
                )
            )
    return definitions


def _display_name(module_name: str) -> str:
    known = KNOWN_SCRAPERS.get(module_name)
    if known:
        return known["name"]
    return " ".join(part.capitalize() for part in module_name.replace("-", "_").split("_") if part)


def _load_scraper(definition: ScraperDefinition) -> LoadedScraper:
    if str(BACKEND_DIR) not in sys.path:
        sys.path.insert(0, str(BACKEND_DIR))

    try:
        module = importlib.import_module(f"Webscrappers.{definition.module}")
        function = getattr(module, definition.function)
        signature = inspect.signature(function)
        is_async = inspect.iscoroutinefunction(function)
        call_style = _detect_call_style(signature)
        loaded_definition = ScraperDefinition(
            id=definition.id,
            name=definition.name,
            module=definition.module,
            function=definition.function,
            is_async=is_async,
            call_style=call_style,
        )
    except Exception as exc:
        return LoadedScraper(
            definition=definition,
            load_error=f"{type(exc).__name__}: {exc}",
        )

    return LoadedScraper(
        definition=loaded_definition,
        callable=function,
        module=module,
        signature=signature,
    )


def _detect_call_style(signature: inspect.Signature) -> str:
    params = list(signature.parameters.values())
    if not params:
        return "keyword_limit"

    param_names = [p.name for p in params]
    if param_names[:2] == ["keyword", "limit"]:
        return "keyword_limit"
    if "keyword" in param_names and "limit" in param_names:
        return "keyword_limit"
    return "keyword_limit"


def _valid_limit(value: Any) -> bool:
    return type(value) is int and 1 <= value <= MAX_PRODUCT_LIMIT


def effective_limit(configured: int, requested: int) -> int:
    # Existing clients always send 10. Smaller explicit requests still narrow results.
    return configured if requested == DEFAULT_LIMIT else min(configured, requested)


def _load_settings_locked(definitions: list[ScraperDefinition]) -> None:
    saved: dict[str, Any] = {}
    saved_cache_days: dict[str, Any] = {}
    saved_limits = {}

    if SETTINGS_PATH.is_file():
        try:
            payload = json.loads(SETTINGS_PATH.read_text(encoding="utf-8"))
            if isinstance(payload, dict):
                if isinstance(payload.get("product_limits"), dict):
                    saved_limits = payload["product_limits"]
                if isinstance(payload.get("enabled"), dict):
                    saved = payload["enabled"]
                if isinstance(payload.get("cache_days"), dict):
                    saved_cache_days = payload["cache_days"]
        except (OSError, ValueError):
            saved = {}
            saved_cache_days = {}

    for definition in definitions:
        configured = saved_limits.get(definition.id)
        _product_limits[definition.id] = configured if _valid_limit(configured) else DEFAULT_LIMIT
        value = saved.get(definition.id)
        _enabled[definition.id] = value if isinstance(value, bool) else True
        _cache_days[definition.id] = _normalize_cache_days(
            saved_cache_days.get(definition.id, DEFAULT_CACHE_DAYS)
        )


def _save_settings_locked() -> None:
    payload = {
        "product_limits": dict(sorted(_product_limits.items())),
        "enabled": dict(sorted(_enabled.items())),
        "cache_days": dict(sorted(_cache_days.items())),
    }
    temp_path = SETTINGS_PATH.with_suffix(".tmp")
    temp_path.write_text(
        json.dumps(payload, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    temp_path.replace(SETTINGS_PATH)


async def _execute_scraper(
    scraper: LoadedScraper,
    keyword: str,
    limit: int,
) -> list[Any]:
    function = scraper.callable

    if function is None:
        raise RuntimeError("Scraper is unavailable.")

    args, kwargs = _build_call_args(scraper, keyword, limit)
    started = time.monotonic()
    module_name = getattr(scraper.module, "__name__", scraper.definition.module)
    logger.info(
        "scraper_invoke scraper=%s keyword=%r function=%s.%s args=%r kwargs=%r start=%s",
        scraper.definition.id,
        keyword,
        module_name,
        scraper.definition.function,
        args,
        kwargs,
        datetime.now(timezone.utc).isoformat(),
    )

    browser_initialization = "not_required"
    if scraper.definition.is_async or inspect.iscoroutinefunction(function):
        if scraper.module is not None:
            browser_initialization = await _await_on_playwright_loop(
                lambda: _ensure_module_runtime_async(scraper.module)
            )
        payload = await _await_on_playwright_loop(lambda: function(*args, **kwargs))
        if inspect.isawaitable(payload):
            payload = await payload
    else:
        if scraper.module is not None:
            browser_initialization = _ensure_module_runtime(scraper.module)
        payload = await run_in_threadpool(function, *args, **kwargs)
        if inspect.isawaitable(payload):
            payload = await payload

    _raise_for_scraper_payload(payload)
    raw_products = _extract_products(payload)
    products = [
        _normalize_product(scraper.definition, item)
        for item in raw_products
    ]
    logger.info(
        "scraper_payload scraper=%s keyword=%r browser_initialization=%s "
        "response_format=%s search_page_loaded=%s raw_products=%s "
        "normalized_products=%s rejected_products=%s duration=%.3fs end=%s",
        scraper.definition.id,
        keyword,
        browser_initialization,
        _response_format(payload),
        payload is not None,
        len(raw_products),
        len(products),
        max(0, len(raw_products) - len(products)),
        time.monotonic() - started,
        datetime.now(timezone.utc).isoformat(),
    )
    return products


def _response_format(payload: Any) -> str:
    if isinstance(payload, list):
        return "list"
    if isinstance(payload, dict):
        for key in ("products", "items", "data", "result"):
            if isinstance(payload.get(key), list):
                return f"dict.{key}"
        return "dict"
    if isinstance(payload, tuple):
        return "tuple"
    return "unexpected"


def _raise_for_scraper_payload(payload: Any) -> None:
    if isinstance(payload, dict):
        if payload.get("success") is False:
            message = (
                payload.get("error")
                or payload.get("message")
                or "scraper reported an unsuccessful search"
            )
            raise RuntimeError(f"scraper reported failure: {message}")
        if payload and not any(
            isinstance(payload.get(key), list)
            for key in ("products", "items", "data", "result")
        ):
            logger.warning(
                "Unexpected scraper payload format: keys=%s",
                sorted(str(key) for key in payload),
            )


async def _run_scraper_with_retry(
    scraper: LoadedScraper,
    keyword: str,
    limit: int,
) -> tuple[list[Any], bool]:
    attempts = SCRAPER_MAX_RETRIES + 1
    last_error: BaseException | None = None

    for attempt in range(attempts):
        try:
            execution = _execute_scraper(scraper, keyword, limit)
            if SCRAPER_TIMEOUT_SECONDS > 0:
                products = await asyncio.wait_for(
                    execution, timeout=SCRAPER_TIMEOUT_SECONDS
                )
            else:
                products = await execution
            return products, attempt > 0
        except asyncio.TimeoutError as exc:
            last_error = exc
            retryable = scraper.definition.is_async and attempt + 1 < attempts
            if not retryable:
                raise
            logger.warning(
                "Scraper %s timed out; retrying once with a fresh runtime",
                scraper.definition.id,
            )
            if scraper.module is not None:
                await _await_on_playwright_loop(
                    lambda: _reset_module_runtime(scraper.module)
                )
        except Exception as exc:
            last_error = exc
            if attempt + 1 >= attempts or not _is_transient_error(exc):
                raise
            logger.warning(
                "Scraper %s hit a transient error (%s); retrying once",
                scraper.definition.id,
                type(exc).__name__,
            )
            if scraper.module is not None:
                await _await_on_playwright_loop(
                    lambda: _reset_module_runtime(scraper.module)
                )

        await asyncio.sleep(0.2 * (attempt + 1))

    if last_error is not None:
        raise last_error
    return [], False


def _get_scraper_lock(scraper_id: str) -> asyncio.Lock:
    lock = _scraper_locks.get(scraper_id)
    if lock is None:
        lock = asyncio.Lock()
        _scraper_locks[scraper_id] = lock
    return lock


def _is_transient_error(exc: BaseException) -> bool:
    if isinstance(exc, (asyncio.TimeoutError, ConnectionError, OSError)):
        return True
    if isinstance(exc, HTTPException) and exc.status_code in (500, 502, 503, 504):
        return True
    text = f"{type(exc).__name__} {exc}"
    return any(marker.lower() in text.lower() for marker in TRANSIENT_ERROR_MARKERS)


def _build_call_args(
    scraper: LoadedScraper,
    keyword: str,
    limit: int,
) -> tuple[list[Any], dict[str, Any]]:
    signature = scraper.signature
    if signature is None:
        return [], {"keyword": keyword, "limit": limit}

    params = list(signature.parameters.values())
    kwargs: dict[str, Any] = {}
    args: list[Any] = []

    for param in params:
        if param.kind in (inspect.Parameter.VAR_POSITIONAL, inspect.Parameter.VAR_KEYWORD):
            continue

        name = param.name
        raw_default = (
            param.default.default if isinstance(param.default, Param) else param.default
        )
        has_default = raw_default is not inspect.Parameter.empty and raw_default is not Ellipsis
        if name == "keyword":
            kwargs["keyword"] = keyword
        elif name == "limit":
            kwargs["limit"] = limit
        elif name in {"include_reviews", "reviews", "details", "debug"}:
            kwargs[name] = bool(raw_default) if has_default else False
        elif name == "review_limit":
            if has_default and isinstance(raw_default, (int, float)):
                kwargs[name] = max(0, min(int(raw_default), limit))
            else:
                kwargs[name] = 0
        elif name == "diag":
            kwargs[name] = []
        elif not has_default:
            # Avoid guessing unknown required params; fallback to keyword/limit only.
            pass

    # If signature accepts keyword/limit positionally without names matching, fallback.
    if "keyword" not in kwargs and params:
        first = params[0]
        if first.name not in {"self", "cls"} and first.kind in (
            inspect.Parameter.POSITIONAL_ONLY,
            inspect.Parameter.POSITIONAL_OR_KEYWORD,
        ):
            args = [keyword, limit]
            kwargs = {}
            return args, kwargs

    return args, kwargs


def _ensure_module_runtime(module: Any) -> str:
    module_name = getattr(module, "__name__", "")
    with _state_lock:
        if module_name in _module_state_ready:
            return
    # Sync runtime init is only a fallback for sync scrapers without STATE browser needs.
    state = getattr(module, "STATE", None)
    if isinstance(state, dict):
        for sem_name, default in (
            ("page_sem", int(getattr(module, "MAX_BROWSER_PAGES", 5) or 5)),
            ("http_sem", int(getattr(module, "MAX_HTTP", 8) or 8)),
            ("review_sem", int(getattr(module, "MAX_CONCURRENT_REVIEW_REQUESTS", 6) or 6)),
        ):
            if sem_name in state and not isinstance(state.get(sem_name), _DualSemaphore):
                state[sem_name] = _DualSemaphore(default)
    with _state_lock:
        _module_state_ready.add(module_name)
    return "ready"


def _prepare_module_state(module: Any) -> dict[str, Any] | None:
    state = getattr(module, "STATE", None)
    if not isinstance(state, dict):
        return None

    sem_defaults = {
        "page_sem": int(getattr(module, "MAX_BROWSER_PAGES", 5) or 5),
        "http_sem": int(getattr(module, "MAX_HTTP", 8) or 8),
        "review_sem": int(getattr(module, "MAX_CONCURRENT_REVIEW_REQUESTS", 6) or 6),
    }
    for sem_name, default in sem_defaults.items():
        current = state.get(sem_name)
        if isinstance(current, _DualSemaphore):
            continue
        implied = sem_name == "page_sem" and hasattr(module, "MAX_BROWSER_PAGES")
        implied = implied or (sem_name == "http_sem" and hasattr(module, "MAX_HTTP"))
        implied = implied or (
            sem_name == "review_sem"
            and hasattr(module, "MAX_CONCURRENT_REVIEW_REQUESTS")
        )
        if sem_name in state or implied:
            state[sem_name] = _DualSemaphore(default)

    if hasattr(module, "SESSION_LOCK") and getattr(module, "SESSION_LOCK") is None:
        try:
            setattr(module, "SESSION_LOCK", asyncio.Lock())
        except Exception:
            pass

    if hasattr(module, "NAVIGATION_TIMEOUT"):
        setattr(module, "NAVIGATION_TIMEOUT", SCRAPER_NAVIGATION_TIMEOUT_MS)
    if hasattr(module, "HTTP_TIMEOUT"):
        setattr(module, "HTTP_TIMEOUT", SCRAPER_HTTP_TIMEOUT_MS)
    return state


def _browser_is_usable(
    module_name: str,
    state: dict[str, Any],
    loop: asyncio.AbstractEventLoop,
) -> bool:
    browser = state.get("browser")
    if browser is None or state.get("context") is None:
        return False
    try:
        if not browser.is_connected():
            return False
    except Exception:
        return False
    runtime = _runtimes.get(module_name)
    return runtime is not None and runtime.loop is loop and runtime.healthy


async def _apply_context_timeouts(state: dict[str, Any]) -> None:
    context = state.get("context")
    if context is None:
        return
    for method_name in ("set_default_navigation_timeout", "set_default_timeout"):
        method = getattr(context, method_name, None)
        if callable(method):
            try:
                await method(SCRAPER_NAVIGATION_TIMEOUT_MS)
            except Exception:
                logger.debug("Could not set Playwright %s", method_name, exc_info=True)


async def _ensure_module_runtime_async(module: Any) -> str:
    module_name = getattr(module, "__name__", "")
    state = _prepare_module_state(module)
    lifespan = getattr(module, "lifespan", None)
    if state is None or not callable(lifespan):
        return "not_required"

    loop = asyncio.get_running_loop()
    runtime = _runtimes.get(module_name)
    if (
        runtime is not None
        and runtime.loop is loop
        and runtime.healthy
        and _browser_is_usable(module_name, state, loop)
    ):
        await _apply_context_timeouts(state)
        return "reused"

    if runtime is not None:
        await _close_module_runtime(module_name)

    try:
        context_manager = lifespan(None)
        await context_manager.__aenter__()
    except Exception as exc:
        detail = "".join(
            traceback.format_exception(type(exc), exc, exc.__traceback__)
        )
        logger.exception("Could not start Playwright runtime for %s", module_name)
        raise RuntimeError(
            f"Playwright runtime initialization failed for {module_name}: "
            f"{type(exc).__name__}: {exc}\n{detail}"
        ) from exc

    _runtimes[module_name] = ModuleRuntime(
        module_name=module_name,
        context_manager=context_manager,
        loop=loop,
    )
    await _apply_context_timeouts(state)
    return "started"


async def _reset_module_runtime(module: Any) -> None:
    module_name = getattr(module, "__name__", "")
    await _close_module_runtime(module_name)


async def _close_module_runtime(module_name: str) -> None:
    runtime = _runtimes.pop(module_name, None)
    if runtime is not None:
        try:
            await runtime.context_manager.__aexit__(None, None, None)
        except Exception:
            logger.debug(
                "Error while closing Playwright runtime for %s",
                module_name,
                exc_info=True,
            )

    loaded = _loaded.get(module_name)
    module = getattr(loaded, "module", None)
    state = getattr(module, "STATE", None)
    if isinstance(state, dict):
        for key in ("playwright", "browser", "context", "session"):
            state.pop(key, None)


async def _close_all_module_runtimes() -> None:
    for module_name in list(_runtimes):
        await _close_module_runtime(module_name)


async def close_scraper_runtimes() -> None:
    global _playwright_loop, _playwright_thread

    loop = _playwright_loop
    thread = _playwright_thread
    if loop is not None and loop.is_running():
        await _await_on_playwright_loop(_close_all_module_runtimes)
        loop.call_soon_threadsafe(loop.stop)
        if thread is not None:
            thread.join(timeout=10)
        if thread is not None and not thread.is_alive():
            loop.close()
        _playwright_loop = None
        _playwright_thread = None
    else:
        await _close_all_module_runtimes()
    _scraper_locks.clear()


def _extract_products(payload: Any) -> list[Any]:
    if isinstance(payload, dict):
        products = payload.get("products")
        if isinstance(products, list):
            return products
        for key in ("items", "data", "result"):
            value = payload.get(key)
            if isinstance(value, list):
                return value
        return []

    if isinstance(payload, list):
        return payload

    if isinstance(payload, tuple) and payload and isinstance(payload[0], list):
        return payload[0]

    return []


def _normalize_product(definition: ScraperDefinition, item: Any) -> Any:
    if not isinstance(item, dict):
        return item

    product = dict(item)
    platform = (
        product.get("platform")
        or product.get("website")
        or product.get("source")
        or product.get("store")
        or definition.name
    )
    if platform is not None:
        product["platform"] = platform
    if product.get("website") is None:
        product["website"] = definition.name
    if product.get("source") is None:
        product["source"] = definition.name

    if product.get("title") is None and product.get("name") is not None:
        product["title"] = product.get("name")
    if product.get("name") is None and product.get("title") is not None:
        product["name"] = product.get("title")

    url = product.get("product_url") or product.get("url") or product.get("link")
    if url is not None:
        product.setdefault("product_url", url)
        product.setdefault("url", url)

    image = product.get("image")
    images = product.get("images")
    if image is None and isinstance(images, list) and images:
        product["image"] = images[0]
    if image is not None and not isinstance(images, list):
        product["images"] = [image]
    elif isinstance(images, list) and image is not None and image not in images:
        product["images"] = [image, *images]

    if product.get("currency") is None:
        product["currency"] = "PKR"

    for key in ("reviews", "review_details", "specifications", "highlights", "variants", "breadcrumbs"):
        if key in product and product[key] is None:
            # Preserve key presence but avoid null-only UI edge cases; keep empty container where sensible.
            if key in {"reviews", "review_details", "highlights", "variants", "breadcrumbs"}:
                product[key] = []

    return product


def _scraper_error_message(exc: Exception) -> str:
    if isinstance(exc, asyncio.TimeoutError):
        return "The scraper timed out before returning results."

    if isinstance(exc, HTTPException):
        detail = exc.detail
        if isinstance(detail, dict):
            message = detail.get("message") or detail.get("error")
            suffix = f" ({message})" if message else ""
            return f"Marketplace HTTP error {exc.status_code}{suffix}"[:500]
        if isinstance(detail, str) and detail.strip():
            return f"Marketplace HTTP error {exc.status_code}: {detail.strip()}"[:500]
        return f"Marketplace HTTP error {exc.status_code}"

    text = str(exc).strip()
    if isinstance(exc, KeyError):
        missing = text.strip("'") or "unknown"
        if missing in {"context", "browser", "playwright", "session"}:
            return f"Browser runtime was unavailable ({missing})."
        return f"Scraper integration error: missing {missing}."

    if isinstance(exc, RuntimeError) and "Browser runtime initialization failed" in text:
        return text

    lowered = text.lower()
    if any(
        marker in lowered
        for marker in ("event loop", "closed pipe", "noneType", "playwright", "browser")
    ):
        return f"Browser lifecycle error ({type(exc).__name__})."
    if any(marker in lowered for marker in ("timed out", "timeout", "navigation")):
        return "Navigation timeout while loading marketplace results."
    if isinstance(exc, (ConnectionError, OSError)):
        return f"Network error while contacting the marketplace ({type(exc).__name__})."

    summary = text[:200] if text else "no error message"
    return f"Scraper implementation error ({type(exc).__name__}): {summary}"
