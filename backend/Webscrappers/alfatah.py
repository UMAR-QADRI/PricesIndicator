# alfatah.py
# Al-Fatah (alfatah.pk) scraper: FastAPI + Playwright + BeautifulSoup
# Version: 3.1.0  (FAST build + search returns ONLY products matching the keyword)
#
# NOTE: alfatah.pk is a Shopify store, so product data comes from Shopify's own
# /products/<handle>.js endpoint (fast, reliable) plus the product page HTML.
# Output attributes are the same as the previous version.
#
# What was made faster:
#   1. One browser is launched once at startup and reused (no launch per request).
#   2. Search pages and product pages are fetched with plain HTTP (no rendering), in parallel.
#   3. The description comes from Shopify's product JSON, so the browser (accordion click)
#      is only opened as a fallback when no description was found.
#   4. Images / fonts / media / trackers are blocked in the browser.
#   5. Fixed sleeps and "networkidle" waits removed.
#   6. Higher concurrency + 5 minute in-memory cache.
#
# Search only returns products that really match the keyword: header/menu/footer/
# recommendation links are ignored, then titles (and brand/tags after scraping) are checked.
#
# Install:
#   pip install fastapi uvicorn playwright beautifulsoup4
#   playwright install chromium
# Run:
#   python alfatah.py

# IMPORTANT: Windows event-loop policy must be configured before
# importing or starting Playwright or Uvicorn.
import sys
import asyncio

if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())

import json
import logging
import math
import os
import re
import time
from contextlib import asynccontextmanager
from decimal import Decimal, InvalidOperation, ROUND_DOWN
from urllib.parse import urljoin, urlparse, urlencode

from bs4 import BeautifulSoup
from fastapi import FastAPI, Query
from fastapi.middleware.cors import CORSMiddleware
from playwright.async_api import async_playwright

try:
    from Webscrappers._timeouts import http_timeout_ms, navigation_timeout_ms
except ModuleNotFoundError:
    from _timeouts import http_timeout_ms, navigation_timeout_ms

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s", datefmt="%H:%M:%S")
log = logging.getLogger("scraper")

# Set HTTP_FAST=0 (environment variable) to force the slower real-browser path everywhere,
# e.g. if the site blocks plain HTTP requests.
HTTP_FAST = os.environ.get("HTTP_FAST", "1") != "0"
BLOCK_MARKERS = ("just a moment", "cf-chl", "attention required", "access denied", "captcha", "enable javascript and cookies")

BASE_URL = "https://alfatah.pk"
NAVIGATION_TIMEOUT = navigation_timeout_ms()
HTTP_TIMEOUT = http_timeout_ms()
MAX_SEARCH_PAGES = 20
SEARCH_WAVE = 4                 # search pages fetched in parallel
MAX_CONCURRENT_PRODUCTS = 12    # product requests in parallel
MAX_BROWSER_PAGES = 5           # real browser tabs in parallel (fallbacks only)
CACHE_TTL = 300                 # seconds
USER_AGENT = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36")

BLOCKED_TYPES = {"image", "media", "font"}
BLOCKED_HOSTS = ("google-analytics", "googletagmanager", "doubleclick", "facebook.net", "facebook.com/tr",
                 "clarity.ms", "hotjar", "tiktok", "snapchat", "pinterest", "klaviyo", "criteo", "googlesyndication")

STATE = {}
CACHE = {}


def cache_get(key):
    hit = CACHE.get(key)
    if hit and time.time() - hit[0] < CACHE_TTL:
        return hit[1]
    CACHE.pop(key, None)
    return None


def cache_set(key, value):
    if len(CACHE) > 500:
        CACHE.clear()
    CACHE[key] = (time.time(), value)


async def block_route(route):
    req = route.request
    if req.resource_type in BLOCKED_TYPES or any(h in req.url for h in BLOCKED_HOSTS):
        await route.abort()
    else:
        await route.continue_()


@asynccontextmanager
async def lifespan(app):
    playwright = await async_playwright().start()
    browser = await playwright.chromium.launch(
        headless=True, args=["--disable-gpu", "--disable-dev-shm-usage", "--no-sandbox"])
    context = await browser.new_context(locale="en-PK", user_agent=USER_AGENT,
                                        viewport={"width": 1365, "height": 900})
    await context.route("**/*", block_route)
    STATE.update(playwright=playwright, browser=browser, context=context,
                 page_sem=asyncio.Semaphore(MAX_BROWSER_PAGES))
    try:
        yield
    finally:
        await context.close()
        await browser.close()
        await playwright.stop()


app = FastAPI(title="Al-Fatah Product Scraper", version="3.1.0", lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_credentials=False,
                   allow_methods=["*"], allow_headers=["*"])


# ----------------------------- Network helpers -----------------------------
async def http_get(url, timeout=HTTP_TIMEOUT):
    """Fast plain HTTP GET through the browser's own network stack (same cookies/UA, no rendering).
    Returns None when blocked / failed so callers fall back to the real browser."""
    if not HTTP_FAST or STATE.get("http_blocked", 0) >= 5:
        return None
    try:
        response = await STATE["context"].request.get(
            url, timeout=timeout, headers={"Accept-Language": "en-PK,en;q=0.9"})
        if not response.ok:
            STATE["http_blocked"] = STATE.get("http_blocked", 0) + (1 if response.status in (401, 403, 429, 503) else 0)
            if response.status != 404:
                log.warning("HTTP %s for %s -> falling back to browser", response.status, url)
            return None
        text = await response.text()
        head = text[:3000].lower()
        if any(m in head for m in BLOCK_MARKERS) and len(text) < 20000:
            STATE["http_blocked"] = STATE.get("http_blocked", 0) + 1
            log.warning("Bot-check page returned for %s -> falling back to browser", url)
            return None
        STATE["http_blocked"] = 0
        return text
    except Exception as exc:
        log.warning("HTTP error for %s: %s", url, exc)
        return None


async def render_html(url, wait_selector=None, wait_ms=4000):
    """Full browser render (only used when plain HTTP is not enough)."""
    async with STATE["page_sem"]:
        page = await STATE["context"].new_page()
        try:
            await page.goto(url, wait_until="domcontentloaded", timeout=NAVIGATION_TIMEOUT)
            if wait_selector:
                try:
                    await page.wait_for_selector(wait_selector, timeout=wait_ms, state="attached")
                except Exception:
                    pass
            return await page.content()
        except Exception as exc:
            log.warning("render failed for %s: %s", url, exc)
            return None
        finally:
            await page.close()


# ---------------------------------------------------------
# GENERAL HELPERS
# ---------------------------------------------------------
def clean_text(value):
    if value is None:
        return None
    value = BeautifulSoup(str(value), "html.parser").get_text(" ", strip=True)
    value = re.sub(r"\s+", " ", value).strip()
    return value or None


def tidy_description(value):
    value = clean_text(value)
    if value:
        value = re.sub(r"([a-z0-9][.!?:])(?=[A-Z])", r"\1 ", value)
    return value


def clean_url(url):
    if not url:
        return None
    url = urljoin(BASE_URL, str(url).strip())
    parsed = urlparse(url)
    if parsed.netloc.lower() not in {"alfatah.pk", "www.alfatah.pk"}:
        return None
    path = parsed.path.rstrip("/")
    if not path:
        return None
    return f"{BASE_URL}{path}"


def handle_from_url(url):
    match = re.search(r"/products/([^/?#]+)", urlparse(url or "").path)
    return match.group(1) if match else None


def price_to_integer(value, already_rupees=True):
    """Convert a price to an integer. Use already_rupees=False only for confirmed paise values."""
    if value is None or isinstance(value, bool):
        return None
    try:
        if isinstance(value, str):
            value = value.replace(",", "")
            value = re.sub(r"(?i)\bPKR\b|\bRs\.?\b|₨", "", value)
            value = value.strip()
            if not value:
                return None
        number = Decimal(str(value))
        if not number.is_finite() or number < 0:
            return None
        if not already_rupees:
            number /= Decimal("100")
        return int(number.quantize(Decimal("1"), rounding=ROUND_DOWN))
    except (InvalidOperation, ValueError, TypeError):
        return None


def empty_product(url, title=None):
    return {"platform": "alfatah", "title": clean_text(title), "price": None, "currency": "PKR",
            "description": None, "image": None, "url": clean_url(url), "sku": None,
            "brand": None, "availability": None}


def absolute_image_url(value):
    if not value:
        return None
    value = str(value).strip()
    if value.startswith("data:"):
        return None
    if value.startswith("//"):
        value = "https:" + value
    elif value.startswith("/"):
        value = urljoin(BASE_URL, value)
    if value.startswith(("https://", "http://")):
        return value
    return None


def extract_image(soup):
    for selector in ('meta[property="og:image"]', 'meta[name="twitter:image"]', 'meta[itemprop="image"]'):
        node = soup.select_one(selector)
        if node:
            image = absolute_image_url(node.get("content"))
            if image:
                return image
    for selector in (".product__media img", ".product-single__media img", ".product__main-photos img",
                     ".product-gallery img", "img[itemprop='image']", "main img"):
        for node in soup.select(selector):
            value = node.get("data-src") or node.get("data-original") or node.get("data-lazy-src") or node.get("src")
            image = absolute_image_url(value)
            if image:
                return image
            srcset = node.get("srcset")
            if srcset:
                image = absolute_image_url(srcset.split(",")[0].strip().split(" ")[0])
                if image:
                    return image
    return None


# ---------------------------------------------------------
# KEYWORD RELEVANCE
# ---------------------------------------------------------
def normalize_for_match(value):
    return re.sub(r"[^a-z0-9]+", "", (value or "").casefold())


def text_matches_keyword(text, keyword):
    """True only if the text really contains what was searched ("lattafa khamrah" == "LattafaKhamrah")."""
    haystack = normalize_for_match(text)
    if not haystack:
        return False
    if normalize_for_match(keyword) in haystack:
        return True
    tokens = [normalize_for_match(t) for t in re.findall(r"[A-Za-z0-9]+", keyword or "")]
    tokens = [t for t in tokens if t]
    return bool(tokens) and all(t in haystack for t in tokens)


# ---------------------------------------------------------
# PRODUCT JSON-LD
# ---------------------------------------------------------
def extract_json_ld(soup):
    output = []
    for script in soup.select('script[type="application/ld+json"]'):
        raw = script.string or script.get_text(strip=True)
        if not raw:
            continue
        try:
            data = json.loads(raw)
        except (json.JSONDecodeError, TypeError):
            continue
        entries = data if isinstance(data, list) else [data]
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            output.append(entry)
            graph = entry.get("@graph")
            if isinstance(graph, list):
                output.extend(item for item in graph if isinstance(item, dict))
    return output


def find_product_schema(soup):
    for item in extract_json_ld(soup):
        item_type = item.get("@type", [])
        if isinstance(item_type, str):
            item_type = [item_type]
        if any(str(value).lower() == "product" for value in item_type):
            return item
    return {}


def first_offer(schema):
    offers = schema.get("offers")
    if isinstance(offers, list):
        offers = offers[0] if offers else {}
    return offers if isinstance(offers, dict) else {}


def extract_schema_price(schema):
    return price_to_integer(first_offer(schema).get("price"), already_rupees=True)


def extract_meta_price(soup):
    for selector in ('meta[property="product:price:amount"]', 'meta[property="og:price:amount"]', 'meta[itemprop="price"]'):
        node = soup.select_one(selector)
        if node and node.get("content"):
            value = price_to_integer(node["content"], already_rupees=True)
            if value is not None:
                return value
    return None


# ---------------------------------------------------------
# SEARCH RESULTS
# ---------------------------------------------------------
def rs_amounts(text):
    return [price_to_integer(m) for m in re.findall(r"(?:Rs\.?|PKR|₨)\s*([\d,]+(?:\.\d+)?)", text or "", re.I)
            if price_to_integer(m) is not None]


NOISE_SELECTORS = ("header", "footer", "nav", "aside", "noscript", "script", "style", "template",
                   "[id*='shopify-section-header']", "[id*='shopify-section-footer']",
                   "[class*='drawer']", "[class*='mega']", "[class*='predictive']", "[class*='recommend']",
                   "[class*='related']", "[class*='recently']", "[class*='upsell']", "[class*='newsletter']",
                   "[class*='announcement']")
RESULT_CONTAINERS = ("[class*='search-result']", "#product-grid", "[class*='product-grid']",
                     "[class*='collection-product']", "[class*='collection__products']", "#MainContent", "main")


def search_results_scope(soup):
    """Only the real search-results grid: drop header/menu/footer/recommendation blocks first."""
    for selector in NOISE_SELECTORS:
        for node in soup.select(selector):
            node.decompose()
    for selector in RESULT_CONTAINERS:
        for node in soup.select(selector):
            if node.select_one("a[href*='/products/']"):
                return node
    return soup


def distinct_handles(node):
    return len({handle_from_url(a.get("href", "")) for a in node.select("a[href*='/products/']")} - {None})


def parse_cards(scope, page_url):
    found = {}
    for link in scope.select("a[href*='/products/']"):
        handle = handle_from_url(urljoin(page_url, link.get("href", "")))
        if not handle:
            continue
        url = f"{BASE_URL}/products/{handle}"
        if url in found:
            continue
        # climb to the card that holds the price, but never into a block holding several products
        card = link
        for _ in range(6):
            if rs_amounts(card.get_text(" ", strip=True)):
                break
            parent = card.parent
            if parent is None or distinct_handles(parent) > 1:
                break
            card = parent
        title_node = card.select_one(".card__heading, .product-title, .product-item__title, h1, h2, h3, h4, "
                                     "[class*='title'], [class*='name']")
        title = clean_text((title_node.get("title") or title_node.get_text(" ", strip=True)) if title_node
                           else link.get("title") or link.get("aria-label") or link.get_text(" ", strip=True))
        if not title:
            img_node = card.select_one("img[alt]")
            title = clean_text(img_node.get("alt")) if img_node else None
        if not title:
            continue
        amounts = rs_amounts(card.get_text(" ", strip=True))
        price = None
        price_node = card.select_one(".price-item--sale, .price-item--regular, .price, [class*='price']")
        if price_node:
            price = price_to_integer(price_node.get_text(" ", strip=True))
        if price is None and amounts:
            price = amounts[0]
        img = card.select_one("img")
        image = None
        if img:
            srcset = (img.get("srcset") or "").split(",")[0].strip().split(" ")[0]
            image = absolute_image_url(img.get("data-src") or img.get("data-original") or srcset or img.get("src"))
        found[url] = {"url": url, "title": title, "image": image, "price": price}
    return list(found.values())


def extract_search_products(html, page_url):
    items = parse_cards(search_results_scope(BeautifulSoup(html, "html.parser")), page_url)
    if not items:  # theme with unusual markup: look at the whole page (relevance is filtered later)
        items = parse_cards(BeautifulSoup(html, "html.parser"), page_url)
    return items


def search_url_for(keyword, number):
    return f"{BASE_URL}/search?{urlencode({'q': keyword, 'type': 'product', 'page': number})}"


async def fetch_search_items(keyword, number, allow_render=False):
    url = search_url_for(keyword, number)
    html = await http_get(url)
    items = extract_search_products(html, url) if html else []
    if not items and (allow_render or html is None):  # html None = plain HTTP failed/blocked
        html = await render_html(url, wait_selector="a[href*='/products/']", wait_ms=5000)
        items = extract_search_products(html, url) if html else []
    return html, items


async def scrape_search_pages(keyword, limit):
    """Products whose title contains the keyword. If none do (keyword only in brand/tags),
    returns the grid items so they can be re-checked after scraping."""
    strict, maybe = {}, {}

    def absorb(items):
        new = 0
        for item in items:
            if item["url"] in strict or item["url"] in maybe:
                continue
            new += 1
            if text_matches_keyword(item["title"], keyword):
                strict[item["url"]] = item
            else:
                maybe[item["url"]] = dict(item, maybe=True)
        return new

    html1, items1 = await fetch_search_items(keyword, 1, allow_render=True)
    if not items1:
        return []
    absorb(items1)
    if len(strict) >= limit:
        return list(strict.values())[:limit]

    expected = None
    if html1:
        m = re.search(r"(\d+)\s+results?\b", BeautifulSoup(html1, "html.parser").get_text(" ", strip=True), re.I)
        expected = int(m.group(1)) if m else None
    per_page = max(len(items1), 1)
    total_pages = (min(MAX_SEARCH_PAGES, math.ceil(expected / per_page) + 1)
                   if expected and expected >= len(items1) else MAX_SEARCH_PAGES)
    next_page = 2
    while next_page <= total_pages and len(strict) < limit:
        wave = list(range(next_page, min(next_page + SEARCH_WAVE, total_pages + 1)))
        strict_before = len(strict)
        results = await asyncio.gather(*[fetch_search_items(keyword, n) for n in wave])
        if not sum(absorb(items) for _, items in results):
            break  # pages ended / repeated
        if strict and len(strict) == strict_before:
            break  # a whole wave without a single relevant product -> relevance exhausted
        next_page += len(wave)

    log.info("search '%s': %d matching, %d other results", keyword, len(strict), len(maybe))
    if strict:
        return list(strict.values())[:limit]
    return list(maybe.values())[:limit]


# ---------------------------------------------------------
# DESCRIPTION EXTRACTION
# ---------------------------------------------------------
DESCRIPTION_XPATH = ("/html[1]/body[1]/main[1]/div[2]/div[1]/div[1]/div[2]/"
                     "div[4]/div[1]/h2[1]/button[1]")

DESCRIPTION_SELECTORS = [".product__description", ".product-single__description", ".product-description",
                         "[itemprop='description']", ".accordion__content .rte", ".accordion__content-inner",
                         ".product__accordion .rte", ".product__info-container .rte",
                         ".rte.product__description", "#description"]


def description_from_soup(soup):
    for selector in DESCRIPTION_SELECTORS:
        for node in soup.select(selector)[:5]:
            text = tidy_description(node.get_text(" ", strip=True))
            if text and len(text) > 20:
                return text
    return None


async def get_description(page):
    """Browser fallback: open the Description accordion and read its panel from the live DOM."""
    button = None
    try:
        candidate = page.locator(f"xpath={DESCRIPTION_XPATH}").first
        if await candidate.count() > 0:
            button = candidate
    except Exception:
        pass

    if button is None:
        try:
            buttons = page.locator("main button")
            for index in range(await buttons.count()):
                candidate = buttons.nth(index)
                try:
                    label = clean_text(await candidate.inner_text())
                    if label and re.fullmatch(r"description\s*:?", label, flags=re.IGNORECASE):
                        button = candidate
                        break
                except Exception:
                    continue
        except Exception:
            pass

    if button is not None:
        try:
            await button.scroll_into_view_if_needed(timeout=3000)
            expanded = await button.get_attribute("aria-expanded")
            if expanded != "true":
                await button.click(timeout=5000)
                await page.wait_for_timeout(250)
        except Exception:
            pass
        try:
            text = await button.evaluate(
                """(button) => {
                    const textOf = el => (el?.innerText || el?.textContent || "").replace(/\\s+/g, " ").trim();
                    const useful = el => { const t = textOf(el); return t.length > 20 && !/^description:?$/i.test(t); };
                    const refs = [button.getAttribute("aria-controls"), button.getAttribute("data-target"),
                                  button.getAttribute("data-bs-target"), button.getAttribute("href")].filter(Boolean);
                    for (let ref of refs) {
                        ref = ref.trim();
                        if (ref.startsWith("#")) ref = ref.slice(1);
                        const panel = document.getElementById(ref);
                        if (useful(panel)) return textOf(panel);
                    }
                    const heading = button.closest("h1,h2,h3,h4,h5,h6");
                    if (heading) {
                        let node = heading.nextElementSibling;
                        for (let i = 0; node && i < 5; i++) {
                            if (useful(node)) return textOf(node);
                            node = node.nextElementSibling;
                        }
                    }
                    const wrappers = [button.closest("details"), button.closest(".accordion"),
                                      button.closest(".accordion-item"), button.closest(".product__accordion"),
                                      button.parentElement?.parentElement, button.parentElement].filter(Boolean);
                    for (const wrapper of wrappers) {
                        const panels = wrapper.querySelectorAll("[role='region'], [id], .accordion__content, " +
                                                                ".accordion__content-inner, .rte, [class*='panel']");
                        for (const panel of panels) {
                            if (panel.contains(button)) continue;
                            if (useful(panel)) return textOf(panel);
                        }
                    }
                    return "";
                }"""
            )
            text = tidy_description(text)
            if text and len(text) > 20:
                return text
        except Exception:
            pass

    for selector in DESCRIPTION_SELECTORS:
        try:
            nodes = page.locator(selector)
            for index in range(min(await nodes.count(), 5)):
                text = tidy_description(await nodes.nth(index).inner_text())
                if text and len(text) > 20:
                    return text
        except Exception:
            continue
    try:
        return description_from_soup(BeautifulSoup(await page.content(), "html.parser"))
    except Exception:
        return None


# ---------------------------------------------------------
# PRODUCT DETAIL SCRAPER
# ---------------------------------------------------------
def normalize_shopify(data):
    if not isinstance(data, dict):
        return {}
    data = dict(data)
    tags = data.get("tags")
    if isinstance(tags, str):
        tags = [t.strip() for t in tags.split(",") if t.strip()]
    data["tags"] = tags or []
    if not data.get("featured_image") and isinstance(data.get("image"), dict):
        data["featured_image"] = data["image"].get("src")
    if not data.get("featured_image") and isinstance(data.get("images"), list) and data["images"]:
        first = data["images"][0]
        data["featured_image"] = first.get("src") if isinstance(first, dict) else first
    return data


async def fetch_shopify_product(handle):
    """Shopify product JSON over plain HTTP (.js gives prices in paise, .json in rupees)."""
    for ext in (".js", ".json"):
        raw = await http_get(f"{BASE_URL}/products/{handle}{ext}")
        if not raw:
            continue
        try:
            parsed = json.loads(raw)
        except (json.JSONDecodeError, TypeError):
            continue
        data = parsed.get("product", parsed) if isinstance(parsed, dict) else None
        if isinstance(data, dict):
            data = normalize_shopify(data)
            data["_ext"] = ext
            return data
    return {}


def api_price(api):
    variants = api.get("variants") or []
    variant = next((v for v in variants if v.get("available")), variants[0] if variants else {})
    value = variant.get("price")
    if value is None:
        return None
    if api.get("_ext") == ".js":  # minor units (paise)
        return price_to_integer(value, already_rupees=False)
    return price_to_integer(value, already_rupees=True)


async def render_product(url, need_description):
    """Browser fallback. Returns (html, description)."""
    async with STATE["page_sem"]:
        page = await STATE["context"].new_page()
        try:
            await page.goto(url, wait_until="domcontentloaded", timeout=NAVIGATION_TIMEOUT)
            try:
                await page.wait_for_selector("h1", timeout=5000, state="attached")
            except Exception:
                pass
            description = await get_description(page) if need_description else None
            return await page.content(), description
        except Exception as exc:
            log.warning("render failed for %s: %s", url, exc)
            return None, None
        finally:
            await page.close()


async def scrape_product(item, semaphore):
    url = clean_url(item.get("url"))
    handle = handle_from_url(url)
    if not url or not handle:
        return None
    url = f"{BASE_URL}/products/{handle}"
    cache_key = ("product", url)
    cached = cache_get(cache_key)
    if cached:
        return dict(cached)

    async with semaphore:
        product = empty_product(url, item.get("title"))
        try:
            api, html = await asyncio.gather(fetch_shopify_product(handle), http_get(url))
            soup = BeautifulSoup(html, "html.parser") if html else None

            description = tidy_description(api.get("description")) or (description_from_soup(soup) if soup else None)
            if soup is None or not description:
                # slow path: real browser (blocked HTTP, or description only in the rendered accordion)
                rendered, browser_description = await render_product(url, need_description=not description)
                if rendered:
                    html = rendered
                    soup = BeautifulSoup(rendered, "html.parser")
                description = description or browser_description
            if soup is None:
                soup = BeautifulSoup("", "html.parser")

            schema = find_product_schema(soup)
            h1 = soup.select_one("h1")
            product["title"] = clean_text(schema.get("name") or (h1.get_text(" ", strip=True) if h1 else None)
                                          or api.get("title") or item.get("title"))

            price = extract_schema_price(schema)
            if price is None:
                price = extract_meta_price(soup)
            if price is None:
                price = api_price(api)
            if price is None:
                price = item.get("price")
            product["price"] = price

            image = schema.get("image")
            if isinstance(image, list):
                image = image[0] if image else None
            if isinstance(image, dict):
                image = image.get("url") or image.get("contentUrl")
            product["image"] = (absolute_image_url(image) or extract_image(soup)
                                or absolute_image_url(api.get("featured_image")) or item.get("image"))

            variants = api.get("variants") or []
            variant = next((v for v in variants if v.get("available")), variants[0] if variants else {})
            product["sku"] = clean_text(schema.get("sku") or variant.get("sku"))

            brand = schema.get("brand")
            if isinstance(brand, dict):
                brand = brand.get("name")
            product["brand"] = clean_text(brand) or clean_text(api.get("vendor"))

            availability = first_offer(schema).get("availability")
            if availability:
                product["availability"] = str(availability).rsplit("/", 1)[-1]
            elif variants and any("available" in v for v in variants):
                product["availability"] = "InStock" if any(v.get("available") for v in variants) else "OutOfStock"

            product["description"] = description or clean_text(schema.get("description"))
            product["_match_text"] = " ".join([product["title"] or "", product["brand"] or "",
                                               api.get("product_type") or "", " ".join(api.get("tags") or [])])
            if html or api:
                cache_set(cache_key, dict(product))
        except Exception as exc:
            log.exception("scrape_product failed for %s", url)
            product["_error"] = str(exc)
        return product


# ---------------------------------------------------------
# API ROUTES
# ---------------------------------------------------------
@app.get("/")
async def home():
    return {"name": "Al-Fatah Product Scraper", "version": "3.1.0", "status": "running",
            "endpoints": {"search": "/api/search?keyword=surf&limit=10",
                          "product": "/api/product?handle=lattafa-khamrah-qahwa-for-unisex-edp-100ml"}}


@app.get("/api/search")
async def search_products(keyword: str = Query(..., min_length=1), limit: int = Query(10, ge=1, le=100)):
    keyword = keyword.strip()
    if not keyword:
        return {"keyword": keyword, "requested_limit": limit, "count": 0, "products": []}
    cache_key = ("search", keyword.casefold(), limit)
    cached = cache_get(cache_key)
    if cached:
        return cached

    items = await scrape_search_pages(keyword, limit)
    semaphore = asyncio.Semaphore(MAX_CONCURRENT_PRODUCTS)
    results = await asyncio.gather(*[scrape_product(item, semaphore) for item in items], return_exceptions=True)
    products = []
    for index, result in enumerate(results):
        item = items[index]
        if isinstance(result, Exception) or not result:
            result = empty_product(item.get("url"), item.get("title"))
            for key in ("price", "image"):
                result[key] = item.get(key)
            result["_match_text"] = item.get("title") or ""
        match_text = result.pop("_match_text", None) or result.get("title") or ""
        result.pop("_error", None)
        # Final relevance check: keep only products that really match the search.
        if text_matches_keyword(match_text, keyword):
            products.append(result)
    response = {"keyword": keyword, "requested_limit": limit, "count": len(products), "products": products}
    cache_set(cache_key, response)
    return response


@app.get("/api/product")
async def get_product(url: str = Query(None), handle: str = Query(None)):
    if not url and handle:
        url = f"{BASE_URL}/products/{handle.strip('/')}"
    if not url:
        return {"error": "Provide either url or handle."}
    url = clean_url(url)
    if not url or not handle_from_url(url):
        return {"error": "Invalid URL. Use an alfatah.pk product URL."}
    product = await scrape_product({"url": url}, asyncio.Semaphore(1))
    if not product:
        return {"error": "Could not scrape this product."}
    product.pop("_error", None)
    product.pop("_match_text", None)
    return product


if __name__ == "__main__":
    import uvicorn

    # Running Uvicorn in this process ensures the Windows event-loop
    # policy configured at the top of this file is applied.
    uvicorn.run(app, host="127.0.0.1", port=8000, reload=False, workers=1)