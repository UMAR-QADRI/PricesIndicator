# chasevalue.py
# Chase Value (chasevalue.pk) scraper: FastAPI + Playwright + BeautifulSoup
# Version: 1.2.0  (FAST build: same output as 1.1.0, much quicker)
#
# What was made faster:
#   1. One browser is launched once at startup and reused (no 2-3s launch per request).
#   2. Search pages and product pages are fetched with plain HTTP (no rendering), in parallel.
#   3. The real browser is opened ONLY when reviews must be rendered by JS (Judge.me etc.),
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
#   python chasevalue.py

import sys
import asyncio
if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())

import html as html_lib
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

BASE_URL = "https://chasevalue.pk"
PLATFORM = "chasevalue"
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


app = FastAPI(title="Chase Value Product Scraper", version="1.2.0", lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_credentials=False,
                   allow_methods=["*"], allow_headers=["*"])


# ----------------------------- Network helpers -----------------------------
async def http_get(url, timeout=HTTP_TIMEOUT):
    """Fast plain HTTP GET through the browser's own network stack (same cookies/UA, no rendering)."""
    try:
        response = await STATE["context"].request.get(
            url, timeout=timeout, headers={"Accept-Language": "en-PK,en;q=0.9"})
        if response.ok:
            return await response.text()
    except Exception:
        pass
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
    value = re.sub(r"(?i)<br\s*/?>|</(?:p|li|div|ul|ol|h[1-6]|tr)>", " ", str(value))
    value = BeautifulSoup(value, "html.parser").get_text(" ", strip=True)
    value = html_lib.unescape(value)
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
    url = urljoin(BASE_URL + "/", str(url).strip())
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or parsed.netloc.lower() not in ("chasevalue.pk", "www.chasevalue.pk"):
        return None
    return urlunparse(("https", "chasevalue.pk", parsed.path.rstrip("/") or "/", "", "", ""))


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


def extract_json_objects(soup, embedded=False):
    selector = ('script#__NEXT_DATA__, script[type="application/json"]' if embedded
                else 'script[type="application/ld+json"]')
    out = []
    for script in soup.select(selector):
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
    for value in (offer.get("price"), offer.get("lowPrice")):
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
def rs_amounts(text):
    return [price_to_integer(m) for m in re.findall(r"(?:Rs\.?|PKR|₨)\s*([\d,]+(?:\.\d+)?)", text or "", re.I)
            if price_to_integer(m) is not None]


def prices_from_node(node):
    """Current/original price from a card or product block. Struck-through = original."""
    struck_nodes = node.select("del, s, strike, [class*='old'], [class*='strike'], [class*='line-through'], "
                               "[class*='original'], [class*='regular'], [class*='cut']")
    original = None
    struck_text = []
    for n in struck_nodes:
        t = n.get_text(" ", strip=True)
        amounts = rs_amounts(t) or ([price_to_integer(t)] if price_to_integer(t) else [])
        if amounts:
            original = original or amounts[0]
            struck_text.append(t)
    text = node.get_text(" ", strip=True)
    for t in struck_text:
        text = text.replace(t, " ", 1)
    amounts = rs_amounts(text)
    current = amounts[0] if amounts else None
    if current is None and original is not None:
        current, original = original, None
    if current is not None and original is None and len(amounts) >= 2 and amounts[1] != current:
        low, high = min(amounts[0], amounts[1]), max(amounts[0], amounts[1])
        current, original = low, high
    if current is not None and original is not None and original <= current:
        original = None
    return current, original


def extract_discount(node):
    text = node.get_text(" ", strip=True) if hasattr(node, "get_text") else str(node or "")
    match = re.search(r"(\d+(?:\.\d+)?)\s*%\s*(?:OFF|off|Off|discount)?", text)
    if match and re.search(r"off|save|discount", text, re.I):
        return f"{match.group(1)}% OFF"
    return None


# ---------------------------- Ratings / reviews ----------------------------
def extract_overall_rating(soup):
    rating = count = None
    badge = soup.select_one("[data-average-rating]")
    if badge:
        rating = number_value(badge.get("data-average-rating"))
        count = integer_count(badge.get("data-number-of-reviews"))
        if rating is not None and not 0 <= rating <= 5:
            rating = None
        if rating:
            return rating, count
    for selector in ('[itemprop="ratingValue"]', "[data-rating]", "[class*='rating-value']", "[class*='average-rating']"):
        for n in soup.select(selector):
            candidate = number_value(n.get("content") or n.get("data-rating") or n.get_text(" ", strip=True))
            if candidate is not None and 0 <= candidate <= 5:
                rating = candidate
                break
        if rating is not None:
            break
    for selector in ('[itemprop="reviewCount"]', "[class*='review-count']", "[class*='reviews-count']"):
        for n in soup.select(selector):
            count = integer_count(n.get("content") or n.get_text(" ", strip=True))
            if count is not None:
                break
        if count is not None:
            break
    return rating, count


def normalize_author(value):
    value = clean_text(value)
    if not value:
        return None
    parts = value.split()
    if len(parts) >= 2 and re.fullmatch(r"[A-Z]{1,3}", parts[0]):
        rest = parts[1:]
        if "".join(w[0] for w in rest).upper().startswith(parts[0]) or rest[0][:2].upper() == parts[0]:
            value = " ".join(rest)
    return value.strip() or None


def extract_review_record(node, page_url=BASE_URL):
    author_node = node.select_one('.jdgm-rev__author, [itemprop="author"], [class*="reviewer"], [class*="review-author"], [class*="author"], [class*="user-name"]')
    rating_node = node.select_one('.jdgm-rev__rating, [data-score], [itemprop="ratingValue"], [data-rating], [class*="rating"], [aria-label*="star" i]')
    date_node = node.select_one(".jdgm-rev__timestamp, time, [itemprop='datePublished'], [class*='date']")
    body_node = node.select_one('.jdgm-rev__body, [itemprop="reviewBody"], [class*="review-text"], [class*="review-content"], [class*="comment"], p')
    rating = None
    if rating_node:
        rating = number_value(rating_node.get("data-score") or rating_node.get("content") or rating_node.get("data-rating") or rating_node.get("aria-label"))
        if rating is None:
            match = re.search(r"width\s*:\s*(\d+(?:\.\d+)?)\s*%", rating_node.get("style", ""), re.I)
            rating = round(float(match.group(1)) / 20, 1) if match else None
        if rating is not None and not 0 <= rating <= 5:
            rating = None
    author = normalize_author(author_node.get_text(" ", strip=True)) if author_node else None
    date = None
    if date_node:
        date = date_node.get("datetime") or date_node.get("content") or clean_text(date_node.get_text(" ", strip=True))
    text = clean_text(body_node.get_text(" ", strip=True)) if body_node else None
    images = []
    for img in node.select("img"):
        url = absolute_image_url(img.get("data-src") or img.get("src"), page_url)
        if url and not re.search(r"avatar|profile|logo|star|rating|placeholder", url, re.I) and url not in images:
            images.append(url)
    if not (author or text):
        return None
    return {"author": author, "rating": rating, "rating_stars": format_rating_stars(rating),
            "date": clean_text(date), "text": text, "images": images[:10]}


def extract_dom_reviews(soup, page_url=BASE_URL):
    reviews, seen = [], set()
    for selector in (".jdgm-rev", ".spr-review", ".stamped-review", "[itemprop='review']", "[class*='review-item']", "[class*='review-card']", "[class*='customer-review']"):
        for node in soup.select(selector):
            if len(node.get_text(" ", strip=True)) > 3500:
                continue
            record = extract_review_record(node, page_url)
            if not record:
                continue
            key = ((record["author"] or "").casefold(), (record["date"] or ""), (record["text"] or "").casefold())
            if key not in seen:
                seen.add(key)
                reviews.append(record)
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
        if not (obj.get("@type") == "Review" or "reviewBody" in obj or "reviewRating" in obj):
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
                  "text": clean_text(obj.get("reviewBody") or obj.get("description")), "images": []}
        if record["author"] or record["text"]:
            reviews.append(record)
        if len(reviews) >= MAX_REVIEWS:
            break
    return reviews


def merge_reviews(*lists):
    merged, seen = [], set()
    for lst in lists:
        for r in lst:
            key = ((r.get("author") or "").casefold(), (r.get("date") or ""), (r.get("text") or "").casefold())
            if key not in seen and any(key):
                seen.add(key)
                r.setdefault("rating_stars", format_rating_stars(r.get("rating")))
                merged.append(r)
            if len(merged) >= MAX_REVIEWS:
                return merged
    return merged


# ------------------------------ Search logic -------------------------------
def handle_from_url(url):
    match = re.search(r"/products/([^/?#]+)", urlparse(url or "").path)
    return match.group(1) if match else None


def normalize_for_match(value):
    return re.sub(r"[^a-z0-9]+", "", (value or "").casefold())


def text_matches_keyword(text, keyword):
    """True only if the text really contains what was searched ("bona papa" == "BonaPapa")."""
    haystack = normalize_for_match(text)
    if not haystack:
        return False
    if normalize_for_match(keyword) in haystack:
        return True
    tokens = [normalize_for_match(t) for t in re.findall(r"[A-Za-z0-9]+", keyword or "")]
    tokens = [t for t in tokens if t]
    return bool(tokens) and all(t in haystack for t in tokens)


NOISE_SELECTORS = ("header", "footer", "nav", "aside", "noscript", "script", "style", "template",
                   "[id*='shopify-section-header']", "[id*='shopify-section-footer']",
                   "[class*='drawer']", "[class*='mega']", "[class*='predictive']", "[class*='recommend']",
                   "[class*='related']", "[class*='recently']", "[class*='upsell']", "[class*='newsletter']",
                   "[class*='announcement']")
RESULT_CONTAINERS = ("[class*='search-result']", "#product-grid", "[class*='product-grid']",
                     "[class*='collection-product']", "[class*='collection__products']", "#MainContent", "main")


def search_results_scope(soup):
    for selector in NOISE_SELECTORS:
        for node in soup.select(selector):
            node.decompose()
    for selector in RESULT_CONTAINERS:
        for node in soup.select(selector):
            if node.select_one("a[href*='/products/']"):
                return node
    return soup


def extract_search_products(html, page_url):
    soup = BeautifulSoup(html, "html.parser")
    scope = search_results_scope(soup)
    found = {}
    for link in scope.select("a[href*='/products/']"):
        handle = handle_from_url(urljoin(page_url, link.get("href", "")))
        if not handle:
            continue
        url = f"{BASE_URL}/products/{handle}"
        if url in found:
            continue
        card = link
        for _ in range(6):
            if rs_amounts(card.get_text(" ", strip=True)):
                break
            if card.parent is None:
                break
            card = card.parent
        title_node = card.select_one("h1, h2, h3, h4, [class*='title'], [class*='name']")
        title = clean_text(title_node.get_text(" ", strip=True) if title_node else link.get("title") or link.get_text(" ", strip=True))
        if not title:
            img_node = card.select_one("img[alt]")
            title = clean_text(img_node.get("alt")) if img_node else None
        if not title:
            continue
        price, original = prices_from_node(card)
        img = card.select_one("img")
        image = None
        if img:
            srcset = (img.get("srcset") or "").split(",")[0].strip().split(" ")[0]
            image = absolute_image_url(img.get("data-src") or srcset or img.get("src"), page_url)
        found[url] = {"url": url, "title": title, "price": price, "original_price": original,
                      "discount": extract_discount(card) or calculate_discount(price, original), "image": image}
    return list(found.values())


async def fetch_search_items(keyword, number, allow_render=False):
    url = f"{BASE_URL}/search?{urlencode({'q': keyword, 'type': 'product', 'page': number})}"
    html = await http_get(url)
    items = extract_search_products(html, url) if html else []
    if not items and allow_render:
        html = await render_html(url, wait_selector="a[href*='/products/']", wait_ms=5000)
        items = extract_search_products(html, url) if html else []
    return html, items


async def scrape_search_pages(keyword, limit):
    """Products whose title contains the keyword. If none do, returns grid items flagged
    maybe=True so the caller can check brand/tags after scraping."""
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
        m = re.search(r"(\d+)\s+results?\s+found", BeautifulSoup(html1, "html.parser").get_text(" ", strip=True), re.I)
        expected = int(m.group(1)) if m else None

    per_page = max(len(items1), 1)
    total_pages = min(MAX_SEARCH_PAGES, math.ceil(expected / per_page)) if expected else MAX_SEARCH_PAGES
    next_page = 2
    while next_page <= total_pages and len(strict) < limit:
        wave = list(range(next_page, min(next_page + SEARCH_WAVE, total_pages + 1)))
        results = await asyncio.gather(*[fetch_search_items(keyword, n) for n in wave])
        if not sum(absorb(items) for _, items in results):
            break
        next_page += len(wave)

    if strict:
        return list(strict.values())[:limit]
    return list(maybe.values())[:limit]


# ---------------------------- Product scraping -----------------------------
def shopify_price(value):
    """/products/<h>.js gives minor units (129900 = Rs 1,299); /products/<h>.json gives "1299.00"."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int):
        return price_to_integer(Decimal(value) / 100)
    if isinstance(value, float):
        return price_to_integer(value / 100)
    return price_to_integer(value)


async def fetch_shopify_product(handle):
    """Shopify product JSON over plain HTTP (no page needed)."""
    data = None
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
            break
        data = None
    if not data:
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


def extract_image(soup, page_url, schema=None):
    if schema:
        value = schema.get("image")
        if isinstance(value, list):
            value = value[0] if value else None
        if isinstance(value, dict):
            value = value.get("url")
        result = absolute_image_url(value, page_url)
        if result:
            return result
    for selector in ('meta[property="og:image"]', 'meta[name="twitter:image"]', "[class*='product'] img", "main img"):
        for node in soup.select(selector):
            result = absolute_image_url(node.get("content") or node.get("data-src") or node.get("src"), page_url)
            if result:
                return result
    return None


REVIEW_ITEM_SELECTOR = ".jdgm-rev, .spr-review, .stamped-review, [itemprop='review']"
REVIEW_WIDGET_REGEX = re.compile(r"jdgm|judge\.?me|stamped|yotpo|loox|shopify-product-reviews|\bspr-", re.I)
LOAD_MORE_SELECTORS = (".jdgm-paginate__load-more", ".jdgm-paginate__next-page", "button:has-text('Load More')",
                       "button:has-text('Show More')", "a:has-text('Load More')", "a[rel='next']")


def reviews_need_browser(soup, html):
    """Decide if a real browser is needed to get the reviews (JS-rendered widgets)."""
    if extract_dom_reviews(soup):
        return False
    schema_count = schema_rating(find_product_schema(soup))[1]
    _, badge_count = extract_overall_rating(soup)
    count = schema_count if schema_count is not None else badge_count
    if count == 0:
        return False
    return bool(REVIEW_WIDGET_REGEX.search(html))


async def render_with_reviews(url):
    """Open the page once, wait for the review widget, load more reviews quickly."""
    async with STATE["page_sem"]:
        page = await STATE["context"].new_page()
        try:
            await page.goto(url, wait_until="domcontentloaded", timeout=NAVIGATION_TIMEOUT)
            try:
                await page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
                await page.wait_for_selector(REVIEW_ITEM_SELECTOR, timeout=5000, state="attached")
            except Exception:
                return await page.content()
            for _ in range(MAX_REVIEWS // 5):
                before = await page.locator(REVIEW_ITEM_SELECTOR).count()
                if before >= MAX_REVIEWS:
                    break
                clicked = False
                for selector in LOAD_MORE_SELECTORS:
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
            return await page.content()
        except Exception:
            return None
        finally:
            await page.close()


def pretty_availability(value):
    value = str(value).rsplit("/", 1)[-1]
    return re.sub(r"(?<=[a-z])(?=[A-Z])", " ", value).replace("_", " ").strip() or None


async def scrape_product(item, semaphore, include_reviews=True):
    url = clean_url(item.get("url"))
    handle = handle_from_url(url)
    if not url or not handle:
        return None
    url = f"{BASE_URL}/products/{handle}"
    cache_key = ("product", url, include_reviews)
    cached = cache_get(cache_key)
    if cached:
        return dict(cached)

    async with semaphore:
        product = empty_product(url, item.get("title"))
        try:
            api, html = await asyncio.gather(fetch_shopify_product(handle), http_get(url))
            soup = BeautifulSoup(html, "html.parser") if html else None

            if include_reviews and (soup is None or reviews_need_browser(soup, html)):
                rendered = await render_with_reviews(url)
                if rendered:
                    html = rendered
                    soup = BeautifulSoup(rendered, "html.parser")
            if soup is None:
                soup = BeautifulSoup("", "html.parser")

            json_objects = extract_json_objects(soup)
            schema = find_product_schema(soup, json_objects)

            h1 = soup.select_one("h1")
            product["title"] = clean_text(api.get("title") or (h1.get_text(" ", strip=True) if h1 else None)
                                          or schema.get("name") or item.get("title"))

            variants = api.get("variants") or []
            variant = next((v for v in variants if v.get("available")), variants[0] if variants else {})

            block = h1
            for _ in range(6):
                if block is None or rs_amounts(block.get_text(" ", strip=True)):
                    break
                block = block.parent
            dom_current, dom_original = prices_from_node(block) if block is not None else (None, None)

            current = shopify_price(variant.get("price")) or schema_price(schema) or dom_current or item.get("price")
            original = shopify_price(variant.get("compare_at_price"))
            if original is None and not variants:
                original = dom_original or item.get("original_price")
            if original is not None and current is not None and original <= current:
                original = None
            product["price"], product["original_price"] = current, original
            product["discount"] = calculate_discount(current, original)

            product["image"] = (absolute_image_url(api.get("featured_image"), url)
                                or extract_image(soup, url, schema) or item.get("image"))
            product["sku"] = clean_text(variant.get("sku") or schema.get("sku"))
            product["brand"] = clean_text(api.get("vendor")) or schema_brand(schema)
            if variants and any("available" in v for v in variants):
                product["availability"] = "In Stock" if any(v.get("available") for v in variants) else "Out Of Stock"
            else:
                availability = get_offer(schema).get("availability")
                product["availability"] = pretty_availability(availability) if availability else None
            product["description"] = tidy_description(api.get("description")) or tidy_description(schema.get("description"))

            rating, count = schema_rating(schema)
            page_rating, page_count = extract_overall_rating(soup)
            product["rating"] = rating if rating is not None else page_rating
            product["review_count"] = count if count is not None else page_count

            if include_reviews:
                reviews = merge_reviews(extract_dom_reviews(soup, url), extract_reviews_from_json(json_objects, url))
                product["reviews"] = reviews[:MAX_REVIEWS]
                if product["review_count"] is None and product["reviews"]:
                    product["review_count"] = len(product["reviews"])
            product["url"], product["currency"] = url, "PKR"
            product["_match_text"] = " ".join([product["title"] or "", product["brand"] or "",
                                               api.get("product_type") or "", " ".join(api.get("tags") or [])])
            if html or api:
                cache_set(cache_key, dict(product))
        except Exception as exc:
            product["_error"] = str(exc)
        return product


# --------------------------------- API -------------------------------------
@app.get("/")
async def home():
    return {"name": "Chase Value Product Scraper", "version": "1.2.0", "status": "running",
            "endpoints": {"search": "/api/search?keyword=bona papa&limit=10&include_reviews=true",
                          "product": "/api/product?url=https://chasevalue.pk/products/<handle>"}}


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
        if text_matches_keyword(match_text, keyword):
            products.append(result)
    response = {"keyword": keyword, "requested_limit": limit, "count": len(products), "products": products}
    cache_set(cache_key, response)
    return response


@app.get("/api/product")
async def get_product(url: str = Query(None), handle: str = Query(None), include_reviews: bool = Query(True)):
    target = url or (f"{BASE_URL}/products/{handle.strip('/')}" if handle else None)
    if not target:
        raise HTTPException(400, "Provide either url or handle.")
    target = clean_url(target)
    if not target or not handle_from_url(target):
        raise HTTPException(400, "Invalid URL. Use a chasevalue.pk product URL (/products/<handle>).")
    product = await scrape_product({"url": target}, asyncio.Semaphore(1), include_reviews)
    if not product:
        raise HTTPException(404, "Could not scrape this product.")
    product.pop("_error", None)
    product.pop("_match_text", None)
    return product


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=8000, reload=False, workers=1)