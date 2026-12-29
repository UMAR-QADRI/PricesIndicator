# shophive.py
# Shophive (shophive.com) scraper: FastAPI + Playwright + BeautifulSoup
# Version: 1.1.0  (FAST build + search returns ONLY products matching the keyword)
#
# What was made faster:
#   1. One browser is launched once at startup and reused (no launch per request).
#   2. Search pages and product pages are fetched with plain HTTP (no rendering), in parallel.
#   3. The real browser is opened ONLY when reviews must be loaded by JS (Magento review tab),
#      and products with 0 reviews skip it completely.
#   4. Images / fonts / media / trackers are blocked in the browser.
#   5. Fixed sleeps and "networkidle" waits replaced by wait-for-selector.
#   6. Higher concurrency + 5 minute in-memory cache.
#   7. Optional include_reviews=false for the fastest possible results.
#
# Install:
#   pip install fastapi uvicorn playwright beautifulsoup4
#   playwright install chromium
# Run:
#   python shophive.py

import sys
import asyncio
if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())

import logging
import os

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s", datefmt="%H:%M:%S")
log = logging.getLogger("scraper")

# Set HTTP_FAST=0 (environment variable) to force the slower real-browser path everywhere,
# e.g. if the site blocks plain HTTP requests.
HTTP_FAST = os.environ.get("HTTP_FAST", "1") != "0"
BLOCK_MARKERS = ("just a moment", "cf-chl", "attention required", "access denied", "captcha", "enable javascript and cookies")

import json
import math
import re
import time
from contextlib import asynccontextmanager
from decimal import Decimal, InvalidOperation, ROUND_DOWN
from urllib.parse import urljoin, urlparse, urlencode, urlunparse

from bs4 import BeautifulSoup
from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from playwright.async_api import async_playwright

try:
    from Webscrappers._timeouts import http_timeout_ms, navigation_timeout_ms
except ModuleNotFoundError:
    from _timeouts import http_timeout_ms, navigation_timeout_ms

BASE_URL = "https://www.shophive.com"
PLATFORM = "shophive"
NAVIGATION_TIMEOUT = navigation_timeout_ms()
HTTP_TIMEOUT = http_timeout_ms()
MAX_SEARCH_PAGES = 20
SEARCH_WAVE = 4                 # search pages fetched in parallel
MAX_CONCURRENT_PRODUCTS = 12    # product requests in parallel
MAX_BROWSER_PAGES = 5           # real browser tabs in parallel (only for JS reviews)
MAX_REVIEWS = 100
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


app = FastAPI(title="Shophive Product Scraper", version="1.1.0", lifespan=lifespan)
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
        except Exception:
            return None
        finally:
            await page.close()


# ----------------------------- General helpers -----------------------------
def clean_text(value):
    if value is None:
        return None
    value = BeautifulSoup(str(value), "html.parser").get_text(" ", strip=True)
    value = re.sub(r"\s+", " ", value).strip()
    return value or None


def clean_url(url):
    if not url:
        return None
    url = urljoin(BASE_URL, str(url).strip())
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or parsed.netloc.lower() not in ("shophive.com", "www.shophive.com"):
        return None
    return urlunparse(("https", "www.shophive.com", parsed.path.rstrip("/") or "/", "", "", ""))


def absolute_image_url(value, page_url=BASE_URL):
    if not value:
        return None
    value = str(value).strip()
    if value.startswith(("data:", "blob:", "javascript:")):
        return None
    if value.startswith("//"):
        value = "https:" + value
    else:
        value = urljoin(page_url, value)
    return value if urlparse(value).scheme in ("http", "https") else None


def price_to_integer(value):
    if value is None or isinstance(value, bool):
        return None
    try:
        if isinstance(value, str):
            value = value.replace(",", "").strip()
            value = re.sub(r"(?i)\bPKR\b|\bRs\.?|₨", "", value).strip()
            if not re.fullmatch(r"\d+(?:\.\d+)?", value):
                return None
        number = Decimal(str(value))
        if not number.is_finite() or number <= 0:
            return None
        return int(number.quantize(Decimal("1"), rounding=ROUND_DOWN))
    except (InvalidOperation, ValueError, TypeError):
        return None


def number_value(value):
    if value is None or isinstance(value, bool):
        return None
    match = re.search(r"\d+(?:\.\d+)?", str(value).replace(",", ""))
    try:
        return float(match.group()) if match else None
    except (ValueError, TypeError):
        return None


def integer_count(value):
    value = number_value(value)
    return int(value) if value is not None else None


def calculate_discount(current, original):
    if current is None or original is None or original <= current or original <= 0:
        return None
    return f"{round((original - current) / original * 100)}% OFF"


def format_rating_stars(rating):
    if rating is None:
        return None
    try:
        rating = max(0, min(5, int(round(float(rating)))))
    except (TypeError, ValueError):
        return None
    return "★" * rating + "☆" * (5 - rating)


def empty_product(url, title=None):
    return {"platform": PLATFORM, "title": clean_text(title), "price": None,
            "original_price": None, "discount": None, "currency": "PKR",
            "description": None, "image": None, "url": clean_url(url), "sku": None,
            "brand": None, "availability": None, "rating": None,
            "review_count": None, "reviews": []}


def visible_text(html):
    """Page text without scripts/styles (replacement for the old body.inner_text)."""
    soup = BeautifulSoup(html or "", "html.parser")
    for node in soup(["script", "style", "noscript", "template"]):
        node.decompose()
    return soup.get_text(" ", strip=True)


# ----------------------------- JSON extraction -----------------------------
def walk_json(value):
    out = []
    if isinstance(value, dict):
        out.append(value)
        for child in value.values():
            out.extend(walk_json(child))
    elif isinstance(value, list):
        for child in value:
            out.extend(walk_json(child))
    return out


def parse_json_script(script):
    raw = script.string or script.get_text(strip=True)
    if not raw or len(raw) > 5_000_000:
        return []
    try:
        return walk_json(json.loads(raw))
    except (json.JSONDecodeError, TypeError):
        return []


def extract_json_objects(soup):
    out = []
    for script in soup.select('script[type="application/ld+json"]'):
        out.extend(parse_json_script(script))
    return out


def find_product_schema(soup, objects=None):
    for obj in (objects if objects is not None else extract_json_objects(soup)):
        types = obj.get("@type", [])
        if isinstance(types, str):
            types = [types]
        if any(str(t).lower() == "product" for t in types):
            return obj
    return {}


def get_offer(schema):
    offer = schema.get("offers")
    if isinstance(offer, list):
        return offer[0] if offer else {}
    return offer if isinstance(offer, dict) else {}


def schema_price(schema):
    offer = get_offer(schema)
    for value in (offer.get("price"), offer.get("lowPrice"), offer.get("priceSpecification")):
        if isinstance(value, dict):
            value = value.get("price")
        result = price_to_integer(value)
        if result is not None:
            return result
    return None


def schema_brand(schema):
    brand = schema.get("brand")
    if isinstance(brand, dict):
        return clean_text(brand.get("name"))
    return clean_text(brand) if isinstance(brand, str) else None


def schema_rating(schema):
    aggregate = schema.get("aggregateRating", {})
    if not isinstance(aggregate, dict):
        return None, None
    rating = number_value(aggregate.get("ratingValue"))
    count = integer_count(aggregate.get("reviewCount") or aggregate.get("ratingCount"))
    if rating is not None and not 0 <= rating <= 5:
        rating = None
    return rating, count


# --------------------------------- Prices ----------------------------------
def main_scope(soup):
    """Product price block, so related/upsell products on the page are ignored."""
    return soup.select_one(".product-info-main, .product-info-price, .product-main") or soup


def magento_prices(scope):
    """Magento exposes prices as data-price-amount on finalPrice / oldPrice spans."""
    current = original = None
    node = scope.select_one('[data-price-type="finalPrice"]')
    if node:
        current = price_to_integer(node.get("data-price-amount")) or price_to_integer(node.get_text(" ", strip=True))
    node = scope.select_one('[data-price-type="oldPrice"]')
    if node:
        original = price_to_integer(node.get("data-price-amount")) or price_to_integer(node.get_text(" ", strip=True))
    if current is not None and original is not None and original <= current:
        original = None
    return current, original


def meta_price(soup):
    for selector in ('meta[property="product:price:amount"]', 'meta[property="og:price:amount"]', 'meta[itemprop="price"]'):
        node = soup.select_one(selector)
        if node:
            value = price_to_integer(node.get("content"))
            if value is not None:
                return value
    return None


def extract_price(soup, schema=None):
    value = magento_prices(main_scope(soup))[0]
    if value is not None:
        return value
    schema = schema if schema is not None else find_product_schema(soup)
    value = schema_price(schema) or meta_price(soup)
    if value is not None:
        return value
    for selector in ['[itemprop="price"]', "[data-price-amount]", ".price-box .price", ".special-price .price",
                     ".product-price", "[class*='current-price']", "[class*='sale-price']"]:
        for node in main_scope(soup).select(selector):
            value = price_to_integer(node.get("content") or node.get("data-price-amount") or node.get_text(" ", strip=True))
            if value is not None:
                return value
    return None


def extract_price_pair(text):
    if not text:
        return None, None
    match = re.search(r"(?:Rs\.?|PKR|₨)\s*([\d,]+)(?:\s+(?:Rs\.?|PKR|₨)\s*([\d,]+))?", text, re.I)
    if not match:
        return None, None
    current, original = price_to_integer(match.group(1)), price_to_integer(match.group(2))
    if current is not None and original is not None and original <= current:
        original = None
    return current, original


def extract_original_price(soup, current=None, schema=None):
    scope = main_scope(soup)
    value = magento_prices(scope)[1]
    if value is not None and (current is None or value > current):
        return value
    for selector in ['meta[property="product:price:regular_amount"]', ".old-price .price", "[class*='old-price']",
                     "[class*='original-price']", "[class*='regular-price']", "[class*='strike-price']",
                     "del", "s"]:
        for node in scope.select(selector):
            value = price_to_integer(node.get("content") or node.get("data-price-amount") or node.get_text(" ", strip=True))
            if value is not None and (current is None or value > current):
                return value
    schema = schema if schema is not None else find_product_schema(soup)
    value = price_to_integer(get_offer(schema).get("highPrice"))
    return value if value is not None and current is not None and value > current else None


def extract_discount(soup, text=""):
    for node in soup.select("[class*='discount'], [class*='off-percent'], [class*='sale-badge'], [class*='product-label'], [class*='badge']"):
        value = clean_text(node.get_text(" ", strip=True))
        match = re.search(r"(\d+(?:\.\d+)?)\s*%\s*(?:OFF)?\b", value or "", re.I)
        if match and re.search(r"off|save|discount|%", value or "", re.I):
            return f"{match.group(1)}% OFF"
    match = re.search(r"(\d+(?:\.\d+)?)\s*%\s*OFF\b", text or "", re.I)
    return f"{match.group(1)}% OFF" if match else None


# ---------------------------- Ratings / reviews ----------------------------
def magento_rating_from_node(node):
    """Magento stars: <div class="rating-result" title="80%"><span style="width:80%">."""
    if node is None:
        return None
    raw = node.get("title") or ""
    match = re.search(r"(\d+(?:\.\d+)?)\s*%", raw)
    if not match:
        inner = node.select_one("span[style*='width'], [style*='width']")
        style = (inner.get("style") if inner else None) or node.get("style") or ""
        match = re.search(r"width\s*:\s*(\d+(?:\.\d+)?)\s*%", style, re.I)
    if not match:
        label = node.select_one("span span")
        raw_text = label.get_text(" ", strip=True) if label else ""
        match = re.search(r"(\d+(?:\.\d+)?)\s*%", raw_text)
    if match:
        value = round(float(match.group(1)) / 20, 1)
        return value if 0 <= value <= 5 else None
    return None


def extract_overall_rating(soup, text=""):
    rating = count = None
    scope = main_scope(soup)
    node = scope.select_one(".product-reviews-summary .rating-result, .rating-summary .rating-result, .rating-result")
    rating = magento_rating_from_node(node)
    if rating is None:
        for selector in ('[itemprop="ratingValue"]', "[data-rating]", "[class*='average-rating']"):
            for n in soup.select(selector):
                candidate = number_value(n.get("content") or n.get("data-rating") or n.get_text(" ", strip=True))
                if candidate is not None and 0 <= candidate <= 5:
                    rating = candidate
                    break
            if rating is not None:
                break
    for selector in ('[itemprop="reviewCount"]', ".reviews-actions a.action.view", ".reviews-actions .action.view",
                     "[class*='review-count']", "[class*='reviews-count']"):
        for n in soup.select(selector):
            raw = clean_text(n.get("content") or n.get_text(" ", strip=True)) or ""
            match = re.search(r"([\d,]+)\s*(?:reviews?|ratings?)?", raw, re.I)
            if match and re.search(r"\d", raw):
                count = integer_count(match.group(1))
                break
        if count is not None:
            break
    if count is None:
        match = re.search(r"([\d,]+)\s+Reviews?\b", text or "", re.I)
        if match:
            count = integer_count(match.group(1))
    return rating, count


def extract_review_images(node, page_url):
    images, seen = [], set()
    excluded = ("avatar", "profile", "logo", "placeholder", "star", "rating", "verified", "payment")
    for image in node.select("img"):
        for candidate in (image.get("data-original"), image.get("data-src"), image.get("src")):
            url = absolute_image_url(candidate, page_url)
            if not url or any(w in url.lower() for w in excluded):
                continue
            path = urlparse(url).path.lower()
            if not path.endswith((".jpg", ".jpeg", ".png", ".webp", ".avif")):
                continue
            if url not in seen:
                seen.add(url)
                images.append(url)
    return images[:10]


def normalize_author(value):
    value = clean_text(value)
    if not value:
        return None
    parts = value.split()
    if len(parts) >= 2 and re.fullmatch(r"[A-Z]{1,3}", parts[0]):
        rest = parts[1:]
        initials = "".join(w[0] for w in rest if w).upper()
        if initials.startswith(parts[0]) or rest[0][:2].upper() == parts[0]:
            value = " ".join(rest)
    return value.strip() or None


def review_key(review):
    author = (review.get("author") or "").casefold()
    date = (review.get("date") or "").casefold()
    text = (review.get("text") or "").casefold()
    return (author, date, text)


def merge_reviews(*review_lists):
    merged, positions = [], {}
    for review_list in review_lists:
        for incoming in review_list:
            if not isinstance(incoming, dict):
                continue
            review = dict(incoming)
            review.setdefault("images", [])
            review["author"] = normalize_author(review.get("author"))
            if review.get("rating_stars") is None:
                review["rating_stars"] = format_rating_stars(review.get("rating"))
            key = review_key(review)
            if not any(key):
                continue
            if key in positions:
                existing = merged[positions[key]]
                for image in review.get("images", []):
                    if image and image not in existing.setdefault("images", []):
                        existing["images"].append(image)
                for field in ("author", "rating", "date", "text"):
                    if existing.get(field) is None and review.get(field) is not None:
                        existing[field] = review[field]
                continue
            positions[key] = len(merged)
            merged.append(review)
            if len(merged) >= MAX_REVIEWS:
                return merged
    return merged


def sanitize_reviews(reviews):
    out = []
    for review in reviews:
        if not isinstance(review, dict):
            continue
        author = normalize_author(review.get("author"))
        text = clean_text(review.get("text"))
        date = clean_text(review.get("date"))
        if text and text.casefold() in ("show more", "load more", "write a review", "be the first to review this product"):
            text = None
        if not author and not text:
            continue
        rating = review.get("rating")
        images = []
        for image in review.get("images") or []:
            if image and image not in images:
                images.append(image)
        out.append({"author": author, "rating": rating,
                    "rating_stars": review.get("rating_stars") or format_rating_stars(rating),
                    "date": date, "text": text, "images": images[:10]})
    return out


def extract_review_record(node, page_url=BASE_URL):
    author_node = node.select_one('.review-author .review-details-value, [itemprop="author"], [class*="reviewer-name"], '
                                  '[class*="review-author"], [class*="author-name"], [class*="user-name"]')
    rating_node = node.select_one(".rating-result, [itemprop='ratingValue'], [data-rating]")
    date_node = node.select_one(".review-date .review-details-value, time, [itemprop='datePublished'], [class*='review-date']")
    body_node = node.select_one('.review-content, [itemprop="reviewBody"], [class*="review-text"], [class*="review-description"]')
    title_node = node.select_one(".review-title, [itemprop='name']")

    author = normalize_author(author_node.get_text(" ", strip=True)) if author_node else None
    rating = magento_rating_from_node(rating_node) if rating_node is not None else None
    if rating is None and rating_node is not None:
        rating = number_value(rating_node.get("content") or rating_node.get("data-rating"))
        if rating is not None and not 0 <= rating <= 5:
            rating = None
    date = None
    if date_node:
        date = date_node.get("datetime") or date_node.get("content") or clean_text(date_node.get_text(" ", strip=True))
    text = clean_text(body_node.get_text(" ", strip=True)) if body_node else None
    if not text and title_node:
        text = clean_text(title_node.get_text(" ", strip=True))
    images = extract_review_images(node, page_url)
    if not any((author, rating is not None, date, text, images)):
        return None
    return {"author": author, "rating": rating, "rating_stars": format_rating_stars(rating),
            "date": clean_text(date), "text": text, "images": images}


def extract_dom_reviews(soup, page_url=BASE_URL):
    reviews = []
    selectors = ["li.review-item", ".review-item", "[itemprop='review']", "[class*='review-item']",
                 "[class*='review-card']", "[class*='customer-review']", "[data-review-id]"]
    for selector in selectors:
        for node in soup.select(selector):
            if len(node.get_text(" ", strip=True)) > 3500:
                continue
            record = extract_review_record(node, page_url)
            if record:
                reviews = merge_reviews(reviews, [record])
            if len(reviews) >= MAX_REVIEWS:
                return reviews
        if reviews:
            break
    return reviews


def extract_reviews_from_json(objects, page_url=BASE_URL):
    reviews = []
    for obj in objects:
        if not isinstance(obj, dict):
            continue
        t = obj.get("@type")
        if not (t == "Review" or "reviewBody" in obj or "reviewRating" in obj):
            continue
        author = obj.get("author")
        if isinstance(author, dict):
            author = author.get("name")
        rating_data = obj.get("reviewRating")
        if isinstance(rating_data, dict):
            rating_data = rating_data.get("ratingValue")
        rating = number_value(rating_data)
        if rating is not None and not 0 <= rating <= 5:
            rating = None
        record = {"author": normalize_author(author), "rating": rating, "rating_stars": format_rating_stars(rating),
                  "date": clean_text(obj.get("datePublished")),
                  "text": clean_text(obj.get("reviewBody") or obj.get("description") or obj.get("name")), "images": []}
        if record["author"] or record["text"]:
            reviews = merge_reviews(reviews, [record])
        if len(reviews) >= MAX_REVIEWS:
            break
    return reviews


REVIEW_ITEM_SELECTOR = "li.review-item, .review-item, [itemprop='review']"


def reviews_need_browser(soup, text, schema):
    """Decide if a real browser is needed to load the reviews (Magento loads them by JS)."""
    if extract_dom_reviews(soup):
        return False
    if re.search(r"be the first to review", text or "", re.I):
        return False
    schema_count = schema_rating(schema)[1]
    _, page_count = extract_overall_rating(soup, text)
    count = schema_count if schema_count is not None else page_count
    if count == 0:
        return False
    if count is None:
        # no sign of any review section at all -> nothing to load
        return bool(soup.select_one("#reviews, #product-review-container, .reviews-actions, "
                                    "#tab-label-reviews-title, [class*='review-list']"))
    return True


async def open_reviews_section(page):
    """Click the Reviews tab (Magento) and load more review pages, waiting on selectors, not sleeps."""
    for selector in ("#tab-label-reviews-title", "a[href='#reviews']", "[data-role='trigger'][href*='review']",
                     "a.action.view", "[role='tab']:has-text('Reviews')", "a:has-text('Reviews')", "button:has-text('Reviews')"):
        try:
            loc = page.locator(selector).first
            if await loc.count() and await loc.is_visible(timeout=300):
                await loc.scroll_into_view_if_needed(timeout=2000)
                await loc.click(timeout=2500)
                break
        except Exception:
            continue
    try:
        await page.wait_for_selector(REVIEW_ITEM_SELECTOR, timeout=4500, state="attached")
    except Exception:
        return
    for _ in range(MAX_REVIEWS // 5):
        before = await page.locator(REVIEW_ITEM_SELECTOR).count()
        if before >= MAX_REVIEWS:
            break
        clicked = False
        for selector in ("button:has-text('Load More')", "button:has-text('Show More')", "a:has-text('Load More')",
                         "a:has-text('Show More')", "#product-review-container .pages-item-next a",
                         ".review-list .pages-item-next a", ".pages-item-next a.next"):
            try:
                loc = page.locator(selector).first
                if await loc.count() and await loc.is_visible(timeout=200) and await loc.is_enabled():
                    await loc.click(timeout=2000)
                    clicked = True
                    break
            except Exception:
                continue
        if not clicked:
            break
        try:
            await page.wait_for_function(
                "([sel, n]) => document.querySelectorAll(sel).length > n",
                arg=[REVIEW_ITEM_SELECTOR, before], timeout=2500)
        except Exception:
            break


async def render_with_reviews(url):
    """Open the page once, open the reviews tab, load more reviews, return final HTML."""
    async with STATE["page_sem"]:
        page = await STATE["context"].new_page()
        try:
            await page.goto(url, wait_until="domcontentloaded", timeout=NAVIGATION_TIMEOUT)
            try:
                await page.wait_for_selector("h1", timeout=4000, state="attached")
            except Exception:
                pass
            await open_reviews_section(page)
            return await page.content()
        except Exception:
            return None
        finally:
            await page.close()


# --------------------------- Product data helpers --------------------------
def extract_image(soup, page_url, schema=None):
    if schema:
        value = schema.get("image")
        if isinstance(value, list):
            value = value[0] if value else None
        if isinstance(value, dict):
            value = value.get("url") or value.get("contentUrl")
        result = absolute_image_url(value, page_url)
        if result:
            return result
    for selector in ('meta[property="og:image"]', 'meta[name="twitter:image"]', 'meta[itemprop="image"]',
                     ".gallery-placeholder img", "[class*='gallery'] img", "[class*='product-image'] img", "main img"):
        for node in soup.select(selector):
            result = absolute_image_url(node.get("content") or node.get("data-zoom-image") or node.get("data-large-image")
                                        or node.get("data-src") or node.get("data-original") or node.get("src"), page_url)
            if result:
                return result
    return None


def get_description(soup, schema):
    selectors = ["#description .value", ".product.attribute.description .value", '[itemprop="description"]',
                 "#description", ".product-description", ".product-info-description", "[class*='product-description']"]
    for selector in selectors:
        for node in soup.select(selector)[:5]:
            text = clean_text(node.get_text(" ", strip=True))
            if text and len(text) > 20:
                return text
    return clean_text(schema.get("description"))


def extract_availability(soup, schema):
    availability = get_offer(schema).get("availability")
    if availability:
        return str(availability).rsplit("/", 1)[-1].replace("_", " ")
    node = soup.select_one('[itemprop="availability"]')
    if node:
        raw = node.get("href") or node.get("content") or node.get_text(" ", strip=True)
        return str(raw).rsplit("/", 1)[-1].replace("_", " ")
    node = soup.select_one(".product-info-stock-sku .stock, .stock.available, .stock.unavailable")
    return clean_text(node.get_text(" ", strip=True)) if node else None



# ------------------------- Keyword relevance filter -------------------------
def normalize_for_match(value):
    return re.sub(r"[^a-z0-9]+", "", (value or "").casefold())


def text_matches_keyword(text, keyword):
    """True only if the text really contains what was searched ("iphone 15" == "iPhone15")."""
    haystack = normalize_for_match(text)
    if not haystack:
        return False
    if normalize_for_match(keyword) in haystack:
        return True
    tokens = [normalize_for_match(t) for t in re.findall(r"[A-Za-z0-9]+", keyword or "")]
    tokens = [t for t in tokens if t]
    return bool(tokens) and all(t in haystack for t in tokens)


# ------------------------------ Search logic -------------------------------
def extract_search_products(html, page_url, keyword=None):
    soup = BeautifulSoup(html, "html.parser")
    found = {}
    for selector in ("li.product-item", ".product-item", ".product-item-info", ".product-card", "[class*='product-item']"):
        cards = soup.select(selector)
        if not cards:
            continue
        for card in cards:
            link = card.select_one("a.product-item-link, a.product-item-photo, a[href]")
            if not link:
                continue
            url = clean_url(urljoin(page_url, link.get("href", "")))
            if not url or urlparse(url).path in ("", "/"):
                continue
            title_node = card.select_one(".product-item-link, .product-item-name, h2, h3, [class*='product-title']")
            title = clean_text(title_node.get_text(" ", strip=True) if title_node else link.get("title") or link.get_text(" ", strip=True))
            if not title:
                img_node = card.select_one("img[alt]")
                title = clean_text(img_node.get("alt")) if img_node else None
            if not title:
                continue
            price, original = magento_prices(card)
            if price is None:
                price, old_text = extract_price_pair(card.get_text(" ", strip=True))
                if original is None and old_text and price and old_text > price:
                    original = old_text
            img = card.select_one("img")
            image = absolute_image_url(img.get("data-src") or img.get("data-original") or img.get("src"), page_url) if img else None
            card_text = card.get_text(" ", strip=True)
            found[url] = {"url": url, "title": title, "price": price, "original_price": original,
                          "discount": extract_discount(card, card_text) or calculate_discount(price, original), "image": image}
        if found:
            break
    return list(found.values())


def search_url_for(keyword, number):
    params = {"q": keyword}
    if number > 1:
        params["p"] = number
    return f"{BASE_URL}/catalogsearch/result/?{urlencode(params)}"


async def fetch_search_items(keyword, number, allow_render=False):
    url = search_url_for(keyword, number)
    html = await http_get(url)
    items = extract_search_products(html, url, keyword) if html else []
    if not items and (allow_render or html is None):  # html None = plain HTTP failed/blocked
        html = await render_html(url, wait_selector="li.product-item, .product-item", wait_ms=6000)
        items = extract_search_products(html, url, keyword) if html else []
    return html, items


def total_results(html):
    """Magento toolbar: 'Items 1-12 of 45' / '45 Items'."""
    if not html:
        return None
    soup = BeautifulSoup(html, "html.parser")
    node = soup.select_one(".toolbar-amount")
    text = node.get_text(" ", strip=True) if node else ""
    match = re.search(r"\bof\s+([\d,]+)", text, re.I) or re.search(r"([\d,]+)\s+Items?\b", text, re.I)
    return integer_count(match.group(1)) if match else None


async def scrape_search_pages(keyword, limit):
    """Products whose title contains the keyword. Magento search is fuzzy (it also returns
    'related' items), so non-matching items are kept only as a fallback and re-checked later
    against title + brand + SKU."""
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

    expected = total_results(html1)
    per_page = max(len(items1), 1)
    total_pages = min(MAX_SEARCH_PAGES, math.ceil(expected / per_page)) if expected else MAX_SEARCH_PAGES
    next_page = 2
    while next_page <= total_pages and len(strict) < limit:
        wave = list(range(next_page, min(next_page + SEARCH_WAVE, total_pages + 1)))
        strict_before = len(strict)
        results = await asyncio.gather(*[fetch_search_items(keyword, n) for n in wave])
        if not sum(absorb(items) for _, items in results):
            break  # pages repeat / ended
        if strict and len(strict) == strict_before:
            break  # a whole wave without a single relevant product -> relevance is exhausted
        next_page += len(wave)

    log.info("search '%s': %d matching, %d other results", keyword, len(strict), len(maybe))
    if strict:
        return list(strict.values())[:limit]
    return list(maybe.values())[:limit]


# ---------------------------- Product scraping -----------------------------
async def scrape_product(item, semaphore, include_reviews=True):
    url = clean_url(item.get("url"))
    if not url:
        return None
    cache_key = ("product", url, include_reviews)
    cached = cache_get(cache_key)
    if cached:
        return dict(cached)

    async with semaphore:
        product = empty_product(url, item.get("title"))
        try:
            html = await http_get(url)
            soup = BeautifulSoup(html, "html.parser") if html else None

            if soup is None:
                # plain HTTP failed -> full render (with reviews if wanted)
                html = await (render_with_reviews(url) if include_reviews else render_html(url, "h1", 5000))
                soup = BeautifulSoup(html or "", "html.parser")
            else:
                schema0 = find_product_schema(soup)
                if include_reviews and reviews_need_browser(soup, visible_text(html), schema0):
                    rendered = await render_with_reviews(url)
                    if rendered:
                        html = rendered
                        soup = BeautifulSoup(rendered, "html.parser")

            json_objects = extract_json_objects(soup)
            schema = find_product_schema(soup, json_objects)
            body_text = visible_text(html)

            h1 = soup.select_one("h1")
            product["title"] = clean_text((h1.get_text(" ", strip=True) if h1 else None) or schema.get("name") or item.get("title"))

            current = extract_price(soup, schema)
            if current is None:
                current = extract_price_pair(body_text)[0] or item.get("price")
            product["price"] = current
            original = extract_original_price(soup, current, schema)
            if original is None:
                original = item.get("original_price")
            if original is not None and current is not None and original <= current:
                original = None
            product["original_price"] = original
            product["discount"] = (extract_discount(main_scope(soup)) or calculate_discount(current, original)
                                   or item.get("discount"))

            product["image"] = extract_image(soup, url, schema) or item.get("image")
            sku_node = soup.select_one(".product.attribute.sku .value, [itemprop='sku']")
            product["sku"] = clean_text(schema.get("sku") or schema.get("productID")
                                        or (sku_node.get_text(" ", strip=True) if sku_node else None))
            product["brand"] = schema_brand(schema)
            product["availability"] = extract_availability(soup, schema)

            rating, count = schema_rating(schema)
            page_rating, page_count = extract_overall_rating(soup, body_text)
            product["rating"] = rating if rating is not None else page_rating
            product["review_count"] = count if count is not None else page_count
            product["description"] = get_description(soup, schema)

            if include_reviews:
                reviews = merge_reviews(extract_dom_reviews(soup, url), extract_reviews_from_json(json_objects, url))
                product["reviews"] = sanitize_reviews(reviews)[:MAX_REVIEWS]
                if product["review_count"] is None and product["reviews"]:
                    product["review_count"] = len(product["reviews"])
            product["url"], product["currency"] = url, "PKR"
            product["_match_text"] = " ".join([product["title"] or "", product["brand"] or "", product["sku"] or ""])
            if html:
                cache_set(cache_key, dict(product))
        except Exception as exc:
            log.exception("scrape_product failed for %s", url)
            product["_error"] = str(exc)
        return product


# --------------------------------- API -------------------------------------
@app.get("/")
async def home():
    return {"name": "Shophive Product Scraper", "version": "1.1.0", "status": "running",
            "endpoints": {"search": "/api/search?keyword=iphone&limit=10&include_reviews=true",
                          "product": "/api/product?url=https://www.shophive.com/apple-iphone-15-pro-max.html"}}


@app.get("/api/search")
async def search_products(keyword: str = Query(..., min_length=1), limit: int = Query(10, ge=1, le=100),
                          include_reviews: bool = Query(True)):
    keyword = clean_text(keyword)
    if not keyword:
        raise HTTPException(400, "Keyword cannot be empty.")
    cache_key = ("search", keyword.casefold(), limit, include_reviews)
    cached = cache_get(cache_key)
    if cached:
        return cached

    items = await scrape_search_pages(keyword, limit)
    semaphore = asyncio.Semaphore(MAX_CONCURRENT_PRODUCTS)
    results = await asyncio.gather(*[scrape_product(item, semaphore, include_reviews) for item in items],
                                   return_exceptions=True)
    products = []
    for index, result in enumerate(results):
        item = items[index]
        if isinstance(result, Exception) or not result:
            result = empty_product(item.get("url"), item.get("title"))
            for key in ("price", "original_price", "discount", "image"):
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
async def get_product(url: str = Query(None), handle: str = Query(None), include_reviews: bool = Query(True)):
    target = url or (urljoin(BASE_URL + "/", handle.strip("/")) if handle else None)
    if not target:
        raise HTTPException(400, "Provide either url or handle.")
    target = clean_url(target)
    if not target:
        raise HTTPException(400, "Invalid URL. Use a Shophive product URL.")
    product = await scrape_product({"url": target}, asyncio.Semaphore(1), include_reviews)
    if not product:
        raise HTTPException(404, "Could not scrape this product.")
    product.pop("_error", None)
    product.pop("_match_text", None)
    return product


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=8000, reload=False, workers=1)