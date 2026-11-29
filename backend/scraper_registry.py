from __future__ import annotations

import asyncio
import importlib
import inspect
import json
import sys
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from fastapi import HTTPException
from starlette.concurrency import run_in_threadpool

BACKEND_DIR = Path(__file__).resolve().parent
WEBSCRAPERS_DIR = BACKEND_DIR / "Webscrappers"
SETTINGS_PATH = BACKEND_DIR / "scraper_settings.json"

DEFAULT_LIMIT = 10
MAX_LIMIT = 10
MAX_CONCURRENT_SCRAPERS = 3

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
_module_state_ready: set[str] = set()


def initialize_registry() -> None:
    global _initialized

    with _init_lock:
        if _initialized:
            return

        definitions = _available_definitions()
        with _settings_lock:
            _enabled.clear()
            _load_settings_locked(definitions)

        for definition in definitions:
            _loaded[definition.id] = _load_scraper(definition)

        _initialized = True


def get_scrapers() -> list[dict[str, Any]]:
    initialize_registry()

    with _settings_lock:
        enabled = dict(_enabled)

    return [
        {
            "id": scraper.definition.id,
            "name": scraper.definition.name,
            "enabled": enabled.get(scraper.definition.id, True),
            "available": scraper.callable is not None,
        }
        for scraper in _loaded.values()
    ]


def set_scraper_enabled(scraper_id: str, enabled: bool) -> dict[str, Any]:
    initialize_registry()

    if scraper_id not in _loaded:
        raise KeyError(scraper_id)

    with _settings_lock:
        previous = _enabled.get(scraper_id, True)
        _enabled[scraper_id] = enabled

        try:
            _save_settings_locked()
        except Exception:
            _enabled[scraper_id] = previous
            raise

    scraper = _loaded[scraper_id]
    return {
        "id": scraper.definition.id,
        "name": scraper.definition.name,
        "enabled": enabled,
        "available": scraper.callable is not None,
    }


async def search_scrapers(
    keyword: str,
    scraper_ids: list[str],
    limit: int = DEFAULT_LIMIT,
) -> dict[str, Any]:
    initialize_registry()

    keyword = keyword.strip()
    limit = max(1, min(limit, MAX_LIMIT))
    selected = list(dict.fromkeys(scraper_ids))

    with _settings_lock:
        enabled = dict(_enabled)

    runnable: list[LoadedScraper] = []
    results: dict[str, list[Any]] = {}
    errors: dict[str, str] = {}

    for scraper_id in selected:
        scraper = _loaded.get(scraper_id)

        if scraper is None:
            errors[scraper_id] = "Unknown scraper."
            continue

        if not enabled.get(scraper_id, True):
            errors[scraper_id] = "This scraper is disabled by the administrator."
            continue

        if scraper.callable is None:
            errors[scraper_id] = "This scraper is currently unavailable."
            continue

        runnable.append(scraper)

    semaphore = asyncio.Semaphore(MAX_CONCURRENT_SCRAPERS)

    async def run_scraper(
        scraper: LoadedScraper,
    ) -> tuple[str, list[Any] | None, str | None]:
        async with semaphore:
            with _settings_lock:
                is_enabled = _enabled.get(scraper.definition.id, True)

            if not is_enabled:
                return (
                    scraper.definition.id,
                    None,
                    "This scraper is disabled by the administrator.",
                )

            try:
                products = await _execute_scraper(scraper, keyword, limit)
                return scraper.definition.id, products, None
            except Exception as exc:
                return scraper.definition.id, None, _scraper_error_message(exc)

    outcomes = await asyncio.gather(*(run_scraper(scraper) for scraper in runnable))

    for scraper_id, products, error in outcomes:
        results[scraper_id] = products or []
        if error is not None:
            errors[scraper_id] = error

    return {
        "keyword": keyword,
        "results": results,
        "errors": errors,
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


def _load_settings_locked(definitions: list[ScraperDefinition]) -> None:
    saved: dict[str, Any] = {}

    if SETTINGS_PATH.is_file():
        try:
            payload = json.loads(SETTINGS_PATH.read_text(encoding="utf-8"))
            if isinstance(payload, dict) and isinstance(payload.get("enabled"), dict):
                saved = payload["enabled"]
        except (OSError, ValueError):
            saved = {}

    for definition in definitions:
        value = saved.get(definition.id)
        _enabled[definition.id] = value if isinstance(value, bool) else True


def _save_settings_locked() -> None:
    payload = {"enabled": dict(sorted(_enabled.items()))}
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

    per_site_limit = max(1, min(limit, MAX_LIMIT))
    payload = await run_in_threadpool(
        _run_scraper_in_worker,
        scraper,
        keyword,
        per_site_limit,
    )

    products = _extract_products(payload)
    products = [_normalize_product(scraper.definition, item) for item in products[:per_site_limit]]
    return products


def _run_scraper_in_worker(
    scraper: LoadedScraper,
    keyword: str,
    limit: int,
) -> Any:
    module = scraper.module
    function = scraper.callable
    if function is None:
        raise RuntimeError("Scraper is unavailable.")

    args, kwargs = _build_call_args(scraper, keyword, limit)

    if scraper.definition.is_async or inspect.iscoroutinefunction(function):
        return asyncio.run(_run_async_call(module, function, args, kwargs))

    if module is not None:
        _ensure_module_runtime(module)
    result = function(*args, **kwargs)
    if inspect.isawaitable(result):
        return asyncio.run(_run_awaitable(module, result))
    return result


async def _run_async_call(module: Any, function: Callable[..., Any], args: list[Any], kwargs: dict[str, Any]) -> Any:
    if module is not None:
        await _ensure_module_runtime_async(module)
    return await function(*args, **kwargs)


async def _run_awaitable(module: Any, awaitable: Any) -> Any:
    if module is not None:
        await _ensure_module_runtime_async(module)
    return await awaitable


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
        has_default = param.default is not inspect.Parameter.empty
        if name == "keyword":
            kwargs["keyword"] = keyword
        elif name == "limit":
            kwargs["limit"] = limit
        elif name in {"include_reviews", "reviews", "details", "debug"}:
            kwargs[name] = bool(param.default) if has_default and isinstance(param.default, bool) else False
        elif name == "review_limit":
            if has_default and isinstance(param.default, (int, float)):
                kwargs[name] = max(0, min(int(param.default), limit))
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


def _ensure_module_runtime(module: Any) -> None:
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


async def _ensure_module_runtime_async(module: Any) -> None:
    module_name = getattr(module, "__name__", "")
    state = getattr(module, "STATE", None)
    if not isinstance(state, dict):
        return

    with _state_lock:
        if module_name in _module_state_ready and bool(state.get("browser") and state.get("context")):
            return
        if module_name in _module_state_ready and not any(k in state for k in ("browser", "context", "playwright")):
            return

    module_src = ""
    try:
        module_src = Path(getattr(module, "__file__", "") or "").read_text(encoding="utf-8", errors="ignore")
    except Exception:
        pass
    needs_browser = any(k in state for k in ("browser", "context", "playwright"))
    if not needs_browser:
        needs_browser = any(
            token in module_src
            for token in (
                "async_playwright",
                "BrowserContext",
                "block_route",
                'STATE["browser"]',
                "STATE['browser']",
            )
        ) and not getattr(module, "IS_API_ONLY", False)
    # Ensure common semaphores/locks exist even if browser init fails.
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
        implied = implied or (sem_name == "review_sem" and hasattr(module, "MAX_CONCURRENT_REVIEW_REQUESTS"))
        if sem_name in state or implied:
            state[sem_name] = _DualSemaphore(default)
    if hasattr(module, "SESSION_LOCK") and getattr(module, "SESSION_LOCK") is None:
        try:
            setattr(module, "SESSION_LOCK", asyncio.Lock())
        except Exception:
            pass

    has_browser = bool(state.get("browser") and state.get("context"))
    if needs_browser and not has_browser:
        try:
            await _initialize_module_browser_state_async(module, state)
        except Exception:
            pass

    with _state_lock:
        _module_state_ready.add(module_name)


async def _initialize_module_browser_state_async(module: Any, state: dict[str, Any]) -> None:
    try:
        from playwright.async_api import async_playwright
    except Exception:
        return

    try:
        playwright = await async_playwright().start()
        browser = await playwright.chromium.launch(
            headless=True,
            args=["--disable-gpu", "--disable-dev-shm-usage", "--no-sandbox"],
        )
        context_kwargs: dict[str, Any] = {
            "viewport": {"width": 1365, "height": 900},
            "locale": "en-PK",
            "user_agent": getattr(
                module,
                "USER_AGENT",
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
            ),
        }
        context = await browser.new_context(**context_kwargs)
        block_route = getattr(module, "block_route", None)
        if callable(block_route):
            try:
                await context.route("**/*", block_route)
            except Exception:
                pass

        state.update({"playwright": playwright, "browser": browser, "context": context})
    except Exception:
        return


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
    if not isinstance(exc, HTTPException):
        return "The scraper failed. Please try again."

    detail = exc.detail

    if isinstance(detail, str) and detail.strip():
        return detail.strip()[:500]

    if detail is not None:
        return json.dumps(detail, default=str)[:500]

    return "The scraper failed. Please try again."
