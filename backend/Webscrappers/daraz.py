# ============================================================
# DARAZ PRODUCT SEARCH API  (FAST build)
# FastAPI + Playwright (async, one shared browser)
#
# Version 5.1.0  -  reviews fixed
#   Search:  GET /api/search?keyword=iphone+17+pro+max&limit=10
#   Options: &reviews=true|false     customer reviews (default true)
#            &review_limit=10        max reviews per product (1-50)
#            &details=true|false     open every product page (slower)
#            &debug=true             adds "review_debug" (why a product has no reviews)
#   Debug:   GET /api/debug/reviews?item_id=123456789   (raw review API answer)
#
# Review strategy (fast first, accurate fallbacks):
#   1. Daraz review API from the warm session page (parallel, rate-limited, retried).
#   2. If blocked/empty for everything: same API called from a real product page
#      (correct referer + cookies).
#   3. Per product still failing: open its product page, read the page's own
#      getReviewList response, then fall back to reading the review DOM.
#   Products whose listing says 0 reviews are skipped (saves time).
#
# Install:  pip install fastapi uvicorn playwright && playwright install chromium
# Run:      python daraz.py
# ============================================================

import sys
import asyncio

if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())

import json
import logging
import math
import re
import time
from contextlib import asynccontextmanager
from typing import Any, Optional
from urllib.parse import quote, urljoin

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from playwright.async_api import async_playwright

try:
    from Webscrappers._timeouts import navigation_timeout_ms
except ModuleNotFoundError:
    from _timeouts import navigation_timeout_ms

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s", datefmt="%H:%M:%S")
log = logging.getLogger("daraz")

# ============================================================
# CONSTANTS
# ============================================================

DARAZ_BASE_URL = "https://www.daraz.pk"

DEFAULT_LIMIT = 10
MAX_LIMIT = 100

NAVIGATION_TIMEOUT = navigation_timeout_ms()
MAX_SEARCH_PAGES = 10
SEARCH_WAVE = 3
DEFAULT_REVIEW_LIMIT = 20
MAX_REVIEWS = 50
REVIEW_PAGE_SIZE = 20
MAX_REVIEW_PAGES = 20
MAX_CONCURRENT_REVIEW_REQUESTS = 6   # simultaneous review API calls (too many = Daraz throttles)
MAX_BROWSER_PAGES = 4
CACHE_TTL = 300

USER_AGENT = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36")

BLOCKED_TYPES = {"image", "media", "font"}
BLOCKED_HOSTS = ("google-analytics", "googletagmanager", "doubleclick", "facebook.net", "facebook.com/tr",
                 "clarity.ms", "hotjar", "tiktok", "snapchat", "pinterest", "criteo", "googlesyndication")
BOT_MARKERS = ("punish", "captcha", "unusual traffic", "slide to verify", "nocaptcha")

STATE: dict = {}
CACHE: dict = {}
SESSION_LOCK: Optional[asyncio.Lock] = None


def cache_get(key):
    hit = CACHE.get(key)
    if hit and time.time() - hit[0] < CACHE_TTL:
        return hit[1]
    CACHE.pop(key, None)
    return None


def cache_set(key, value):
    if len(CACHE) > 300:
        CACHE.clear()
    CACHE[key] = (time.time(), value)


async def block_route(route):
    req = route.request
    if req.resource_type in BLOCKED_TYPES or any(h in req.url for h in BLOCKED_HOSTS):
        await route.abort()
    else:
        await route.continue_()


# ============================================================
# APPLICATION
# ============================================================

@asynccontextmanager
async def lifespan(app):
    global SESSION_LOCK
    SESSION_LOCK = asyncio.Lock()
    playwright = await async_playwright().start()
    browser = await playwright.chromium.launch(
        headless=True, args=["--disable-gpu", "--disable-dev-shm-usage", "--no-sandbox"])
    context = await browser.new_context(viewport={"width": 1440, "height": 900}, locale="en-PK",
                                        timezone_id="Asia/Karachi", user_agent=USER_AGENT)
    await context.route("**/*", block_route)
    STATE.update(playwright=playwright, browser=browser, context=context, session=None,
                 page_sem=asyncio.Semaphore(MAX_BROWSER_PAGES),
                 review_sem=asyncio.Semaphore(MAX_CONCURRENT_REVIEW_REQUESTS))
    try:
        await get_session()
    except Exception as exc:
        log.warning("warm-up failed (will retry on first search): %s", exc)
    try:
        yield
    finally:
        await context.close()
        await browser.close()
        await playwright.stop()


app = FastAPI(title="Daraz Product Search API",
              description="Search and enrich Daraz products using Playwright", version="5.1.0",
              lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_credentials=True,
                   allow_methods=["*"], allow_headers=["*"])


async def get_session():
    """One long-lived tab on daraz.pk; same-origin fetch() calls run from it."""
    async with SESSION_LOCK:
        page = STATE.get("session")
        try:
            usable = page is not None and not page.is_closed() and page.url.startswith("http")
            if usable and any(m in page.url.lower() for m in ("punish", "captcha")):
                usable = False
        except Exception:
            usable = False
        if not usable:
            if page is not None:
                try:
                    await page.close()
                except Exception:
                    pass
            page = await STATE["context"].new_page()
            await page.goto(DARAZ_BASE_URL + "/", wait_until="domcontentloaded", timeout=NAVIGATION_TIMEOUT)
            STATE["session"] = page
        return page


# ============================================================
# TEXT / NUMBER / URL HELPERS
# ============================================================

def clean_text(value: Any) -> Optional[str]:
    if value is None:
        return None
    value = re.sub(r"\s+", " ", str(value)).strip()
    return value or None


def normalize_text(value: Optional[str]) -> str:
    if not value:
        return ""
    value = re.sub(r"[^a-z0-9]+", " ", str(value).lower())
    return re.sub(r"\s+", " ", value).strip()


def normalize_for_match(value):
    return re.sub(r"[^a-z0-9]+", "", (value or "").casefold())


def text_matches_keyword(text, keyword):
    haystack = normalize_for_match(text)
    if not haystack:
        return False
    if normalize_for_match(keyword) in haystack:
        return True
    tokens = [normalize_for_match(t) for t in re.findall(r"[A-Za-z0-9]+", keyword or "")]
    tokens = [t for t in tokens if t]
    return bool(tokens) and all(t in haystack for t in tokens)


def parse_number(value: Any):
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return value
    value = str(value).replace(",", "").replace("₨", "").replace("Rs.", "").replace("Rs", "").strip()
    match = re.search(r"\d+(?:\.\d+)?", value)
    if not match:
        return None
    number = match.group(0)
    try:
        return float(number) if "." in number else int(number)
    except (ValueError, TypeError):
        return None


def parse_review_count(value: Any):
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return int(value)
    match = re.search(r"([\d,.]+)\s*([km])?", str(value).lower().strip(), re.IGNORECASE)
    if not match:
        return None
    try:
        number = float(match.group(1).replace(",", ""))
    except ValueError:
        return None
    if match.group(2) == "k":
        number *= 1000
    elif match.group(2) == "m":
        number *= 1000000
    return int(number)


def parse_rating(value: Any):
    if value is None or isinstance(value, bool):
        return None
    match = re.search(r"(?<!\d)([0-5](?:\.\d+)?)(?!\d)", str(value))
    if not match:
        return None
    try:
        rating = float(match.group(1))
    except ValueError:
        return None
    return rating if 0 <= rating <= 5 else None


def normalize_url(url: Optional[str]) -> Optional[str]:
    if not url:
        return None
    url = str(url).strip()
    if url.startswith("//"):
        return "https:" + url
    if url.startswith("/"):
        return urljoin(DARAZ_BASE_URL, url)
    return url


def extract_product_id(url: Optional[str]) -> Optional[str]:
    if not url:
        return None
    for pattern in (r"-i(\d+)-", r"-i(\d+)\.html", r"/i(\d+)\.html", r"i(\d+)\.html"):
        match = re.search(pattern, url, re.IGNORECASE)
        if match:
            return match.group(1)
    return None


def format_rating_stars(rating):
    if rating is None:
        return None
    try:
        rating = max(0, min(5, int(round(float(rating)))))
    except (TypeError, ValueError):
        return None
    return "★" * rating + "☆" * (5 - rating)


def discount_text(price, original, raw=None):
    if price is not None and original is not None and original > price > 0:
        return f"-{round((original - price) / original * 100)}%"
    if raw:
        match = re.search(r"(\d+)\s*%", str(raw))
        if match:
            return f"-{match.group(1)}%"
    return None


def stock_from(value, price):
    if isinstance(value, str):
        low = value.strip().lower()
        if low in ("true", "1", "yes", "in stock", "instock"):
            value = True
        elif low in ("false", "0", "no", "out of stock", "outofstock"):
            value = False
    if value is True:
        return "In Stock", True
    if value is False:
        return "Out of Stock", False
    if price is not None:
        return "In Stock", True
    return "Unknown", None


def empty_product():
    return {"title": None, "price": None, "original_price": None, "discount": None, "currency": "PKR",
            "availability": "Unknown", "in_stock": None, "seller": None, "seller_rating": None,
            "rating": None, "review_count": None, "image": None, "product_url": None, "product_id": None,
            "brand": None, "shipping": None, "delivery": None, "reviews": []}


# ============================================================
# SEARCH: Daraz JSON endpoint (primary)
# ============================================================

AJAX_FETCH_JS = """
async (url) => {
  try {
    const r = await fetch(url, {credentials: 'include', headers: {'accept': 'application/json, text/plain, */*', 'x-requested-with': 'XMLHttpRequest'}});
    const t = await r.text();
    try { return {status: r.status, json: JSON.parse(t)}; }
    catch (e) { return {status: r.status, json: null, head: t.slice(0, 400)}; }
  } catch (e) { return {status: 0, json: null, head: String(e)}; }
}
"""


def list_items(data):
    if not isinstance(data, dict):
        return []
    mods = data.get("mods")
    items = (mods.get("listItems") if isinstance(mods, dict) else None) or data.get("listItems") or []
    return [i for i in items if isinstance(i, dict)]


def product_from_item(item):
    title = clean_text(item.get("name") or item.get("title"))
    if not title:
        return None
    p = empty_product()
    url = normalize_url(item.get("itemUrl") or item.get("productUrl") or item.get("url"))
    if url:
        url = url.split("?")[0]
    price = parse_number(item.get("price") if item.get("price") not in (None, "") else item.get("priceShow"))
    original = parse_number(item.get("originalPrice") if item.get("originalPrice") not in (None, "")
                            else item.get("originalPriceShow"))
    if original is not None and (price is None or original <= price):
        original = None
    p.update(title=title, price=price, original_price=original,
             discount=discount_text(price, original, item.get("discount")),
             seller=clean_text(item.get("sellerName")), brand=clean_text(item.get("brandName")),
             rating=parse_rating(item.get("ratingScore")), review_count=parse_review_count(item.get("review")),
             image=normalize_url(item.get("image")), product_url=url,
             product_id=str(item.get("itemId") or extract_product_id(url) or "") or None)
    p["availability"], p["in_stock"] = stock_from(item.get("inStock"), price)
    return p


async def ajax_search_page(keyword, number):
    page = await get_session()
    url = f"{DARAZ_BASE_URL}/catalog/?ajax=true&q={quote(keyword)}&page={number}"
    try:
        res = await page.evaluate(AJAX_FETCH_JS, url)
    except Exception as exc:
        log.warning("ajax search failed: %s", exc)
        return None, []
    data = (res or {}).get("json")
    if not isinstance(data, dict) or not list_items(data):
        head = ((res or {}).get("head") or "").lower()
        if any(m in head for m in BOT_MARKERS):
            log.warning("Daraz returned a bot-check page (status %s)", (res or {}).get("status"))
        else:
            log.info("ajax page %s: no items (status %s)", number, (res or {}).get("status"))
        return None, []
    return data, list_items(data)


# ============================================================
# SEARCH: rendered cards (fallback, ONE browser call)
# ============================================================

DOM_CARDS_JS = r"""
() => {
  const clean = s => (s || '').replace(/\s+/g, ' ').trim();
  const first = (root, sels) => { for (const s of sels) { for (const el of root.querySelectorAll(s)) { const t = clean(el.innerText); if (t) return t; } } return null; };
  let cards = [...document.querySelectorAll('[data-qa-locator="product-item"]')];
  if (!cards.length) cards = [...document.querySelectorAll('div[class*="product"], div[class*="Product"]')].filter(c => c.querySelector('a[href*="/products/"]'));
  cards = cards.filter(c => !cards.some(o => o !== c && c.contains(o)));
  return cards.map(card => {
    const link = card.querySelector('a[href*="/products/"]');
    const img = [...card.querySelectorAll('img')].map(i => i.getAttribute('src') || i.getAttribute('data-src') || i.getAttribute('data-original') || '').find(Boolean);
    let title = first(card, ['[data-qa-locator="product-title"]', '[data-qa-locator="product-item-title"]', '[class*="title"]', 'h1,h2,h3,h4']);
    if (!title && link) title = clean(link.getAttribute('title') || link.innerText);
    return {
      title, url: link ? link.getAttribute('href') : null, image: img || null,
      price: first(card, ['[data-qa-locator="product-price"]', '[class*="price"]']),
      original: first(card, ['[data-qa-locator="product-original-price"]', 'del', 's', '[class*="origin"]']),
      discount: first(card, ['[data-qa-locator="product-discount"]', '[class*="discount"]']),
      rating: first(card, ['[data-qa-locator="product-rating"]', '[class*="rating"]']),
      seller: first(card, ['[data-qa-locator="shop-name"]', '[class*="shop-name"]', '[class*="seller"]']),
      brand: first(card, ['[data-qa-locator="product-brand"]', '[class*="brand"]']),
      text: clean(card.innerText)
    };
  });
}
"""


def product_from_dom(d):
    title = clean_text(d.get("title"))
    if not title:
        return None
    p = empty_product()
    url = normalize_url(d.get("url"))
    if url:
        url = url.split("?")[0]
    text = d.get("text") or ""
    price = parse_number(d.get("price")) if d.get("price") and re.search(r"Rs|₨", d["price"]) else None
    if price is None:
        m = re.search(r"(?:Rs\.?|₨)\s*([\d,]+(?:\.\d+)?)", text, re.I)
        price = parse_number(m.group(1)) if m else None
    original = parse_number(d.get("original"))
    if original is not None and (price is None or original <= price):
        original = None
    review_count = None
    for pattern in (r"([\d,.]+\s*[km]?)\s*Ratings?", r"([\d,.]+\s*[km]?)\s*Reviews?"):
        m = re.search(pattern, text, re.I)
        if m:
            review_count = parse_review_count(m.group(1))
            break
    shipping = re.search(r"Free (?:Shipping|Delivery)", text, re.I)
    p.update(title=title, price=price, original_price=original,
             discount=discount_text(price, original, d.get("discount")),
             seller=clean_text(d.get("seller")), brand=clean_text(d.get("brand")),
             rating=parse_rating(d.get("rating")), review_count=review_count,
             image=normalize_url(d.get("image")), product_url=url, product_id=extract_product_id(url),
             shipping=clean_text(shipping.group(0)) if shipping else None)
    low = normalize_text(text)
    if any(x in low for x in ("out of stock", "sold out", "currently unavailable")):
        p["availability"], p["in_stock"] = "Out of Stock", False
    else:
        p["availability"], p["in_stock"] = stock_from(None, price)
    return p


async def dom_search(keyword):
    url = f"{DARAZ_BASE_URL}/catalog/?q={quote(keyword)}"
    async with STATE["page_sem"]:
        page = await STATE["context"].new_page()
        try:
            await page.goto(url, wait_until="domcontentloaded", timeout=NAVIGATION_TIMEOUT)
            try:
                await page.wait_for_selector('[data-qa-locator="product-item"], a[href*="/products/"]',
                                             timeout=8000, state="attached")
            except Exception:
                log.warning("DOM fallback: no product cards appeared for '%s'", keyword)
                return []
            for _ in range(3):
                await page.mouse.wheel(0, 1400)
                await page.wait_for_timeout(350)
            rows = await page.evaluate(DOM_CARDS_JS)
        except Exception as exc:
            log.warning("DOM fallback failed: %s", exc)
            return []
        finally:
            await page.close()
    return [p for p in (product_from_dom(r) for r in rows or []) if p]


# ============================================================
# SEARCH: orchestration + relevance filter
# ============================================================

async def search_products_raw(keyword, limit):
    strict, loose, seen = [], [], set()

    def absorb(products):
        new = 0
        for p in products:
            key = p.get("product_id") or p.get("product_url") or normalize_text(p.get("title"))
            if not key or key in seen:
                continue
            seen.add(key)
            new += 1
            if text_matches_keyword(p["title"], keyword):
                strict.append(p)
            elif text_matches_keyword(f"{p['title']} {p.get('brand') or ''}", keyword):
                loose.append(p)
        return new

    data, items = await ajax_search_page(keyword, 1)
    if data is None:
        log.info("search '%s': using rendered-card fallback", keyword)
        absorb(await dom_search(keyword))
    else:
        absorb([p for p in (product_from_item(i) for i in items) if p])
        main = data.get("mainInfo") if isinstance(data.get("mainInfo"), dict) else {}
        total = parse_number(main.get("totalResults"))
        page_size = parse_number(main.get("pageSize")) or len(items) or 40
        total_pages = min(MAX_SEARCH_PAGES, math.ceil(total / page_size)) if total else MAX_SEARCH_PAGES
        next_page = 2
        while next_page <= total_pages and len(strict) < limit:
            wave = list(range(next_page, min(next_page + SEARCH_WAVE, total_pages + 1)))
            before = len(strict)
            results = await asyncio.gather(*[ajax_search_page(keyword, n) for n in wave])
            new = 0
            for d, its in results:
                if d is not None:
                    new += absorb([p for p in (product_from_item(i) for i in its) if p])
            if not new:
                break
            if strict and len(strict) == before:
                break
            next_page += len(wave)

    log.info("search '%s': %d matching, %d brand-only matches", keyword, len(strict), len(loose))
    return (strict or loose)[:limit]


# ============================================================
# REVIEWS
# ============================================================

def clean_review_images(values):
    images = []
    for value in values or []:
        if isinstance(value, dict):
            value = value.get("url") or value.get("src") or value.get("image") or value.get("original")
        if not value:
            continue
        url = normalize_url(clean_text(value))
        if url and url.startswith("http") and url not in images:
            images.append(url)
    return images[:10]


def make_review(author, rating, date, text, images):
    author = clean_text(author)
    if author:
        author = re.sub(r"^by\s+", "", author, flags=re.IGNORECASE).strip() or None
    text, date = clean_text(text), clean_text(date)
    rating = parse_rating(rating)
    if rating is not None and float(rating).is_integer():
        rating = int(rating)
    images = clean_review_images(images)
    if not text and not images and rating is None:
        return None
    if not author and not text and not images:
        return None
    return {"author": author, "rating": rating, "rating_stars": format_rating_stars(rating),
            "date": date, "text": text, "images": images}


def merge_reviews(*review_lists, limit=MAX_REVIEWS):
    merged, seen = [], set()
    for review_list in review_lists:
        for review in review_list:
            if not review:
                continue
            key = ((review.get("author") or "").casefold(), (review.get("date") or "").casefold(),
                   (review.get("text") or "").casefold())
            if key in seen:
                continue
            seen.add(key)
            merged.append(review)
            if len(merged) >= limit:
                return merged
    return merged


def _looks_like_review(d):
    return isinstance(d, dict) and any(k in d for k in ("reviewContent", "buyerName", "reviewTime", "reviewRateId"))


def find_review_items(node, depth=0):
    """Find the list of review dicts anywhere in the JSON (survives layout changes)."""
    if depth > 6:
        return []
    if isinstance(node, list):
        if node and any(_looks_like_review(i) for i in node):
            return [i for i in node if isinstance(i, dict)]
        for v in node[:5]:
            found = find_review_items(v, depth + 1)
            if found:
                return found
    elif isinstance(node, dict):
        items = node.get("items")
        if isinstance(items, list) and items and any(_looks_like_review(i) for i in items):
            return [i for i in items if isinstance(i, dict)]
        for v in node.values():
            if isinstance(v, (dict, list)):
                found = find_review_items(v, depth + 1)
                if found:
                    return found
    return []


def find_key(node, key, depth=0):
    if depth > 6:
        return None
    if isinstance(node, dict):
        if isinstance(node.get(key), dict):
            return node[key]
        for v in node.values():
            if isinstance(v, (dict, list)):
                found = find_key(v, key, depth + 1)
                if found:
                    return found
    elif isinstance(node, list):
        for v in node[:5]:
            found = find_key(v, key, depth + 1)
            if found:
                return found
    return None


def reviews_from_items(items):
    out = []
    for item in items or []:
        images = item.get("images") or item.get("reviewImages") or item.get("reviewImageList") or []
        if isinstance(images, (str, dict)):
            images = [images]
        rating = item.get("rating")
        if rating is None:
            rating = item.get("ratingValue")
        review = make_review(
            item.get("buyerName") or item.get("userName") or item.get("nickName") or item.get("authorName"),
            rating,
            item.get("reviewTime") or item.get("boughtDate") or item.get("date"),
            item.get("reviewContent") or item.get("content") or item.get("reviewTitle"),
            images)
        if review:
            out.append(review)
    return out


async def review_page(page, product_id, page_no, size):
    """One review API call. Returns (items, paging, error).
    items is None when the API could not be read (blocked/non-JSON); [] means 'no reviews'."""
    url = f"/pdp/review/getReviewList?itemId={product_id}&pageSize={size}&filter=0&sort=0&pageNo={page_no}"
    err = "error"
    async with STATE["review_sem"]:
        for attempt in range(2):
            try:
                res = await page.evaluate(AJAX_FETCH_JS, url)
            except Exception as exc:
                err = f"evaluate: {exc}"[:120]
                res = None
            data = (res or {}).get("json")
            if isinstance(data, (dict, list)):
                return find_review_items(data), (find_key(data, "paging") or {}), None
            head = ((res or {}).get("head") or "").lower()
            err = "blocked" if any(m in head for m in BOT_MARKERS) else f"non-json status {(res or {}).get('status')}"
            await asyncio.sleep(0.5 * (attempt + 1))
    return None, {}, err


async def fetch_reviews_api(page, product_id, limit):
    """Returns (reviews | None, status). None = API unusable (caller should fall back)."""
    if not product_id:
        return [], "no_id"
    size = max(5, min(REVIEW_PAGE_SIZE, limit))
    items, paging, err = await review_page(page, product_id, 1, size)
    if items is None:
        return None, err
    reviews = reviews_from_items(items)
    got = len(items)
    total_pages = parse_number(paging.get("totalPages")) or 1
    if got and len(reviews) < limit and total_pages > 1:
        needed = math.ceil(limit / got)
        pages = list(range(2, min(int(total_pages), needed, MAX_REVIEW_PAGES) + 1))
        results = await asyncio.gather(*[review_page(page, product_id, n, size) for n in pages])
        for its, _, _ in results:
            if its:
                reviews.extend(reviews_from_items(its))
    return merge_reviews(reviews, limit=limit), "api"


REVIEW_DOM_JS = r"""
() => {
  const clean = s => (s || '').replace(/\s+/g, ' ').trim();
  const out = [];
  const nodes = document.querySelectorAll('.mod-reviews .item, [class*="review-item"], [class*="ReviewItem"]');
  for (const it of nodes) {
    const content = it.querySelector('.item-content .content, .content, [class*="content"]');
    const author = it.querySelector('.middle span, [class*="author"], [class*="buyer"], [class*="user"]');
    const date = it.querySelector('.top .title.right, .title.right, [class*="date"], [class*="time"]');
    const starImgs = [...it.querySelectorAll('.container-star img, .star-list img, [class*="star"] img')];
    let rating = null;
    if (starImgs.length === 5) rating = starImgs.filter(i => (i.getAttribute('src') || '').includes('TB19ZvEgfDH8KJjy1XcXXcpdXXa')).length;
    const imgs = [...it.querySelectorAll('.review-image img, .review-images img, [class*="review-image"] img')].map(i => i.getAttribute('src') || i.getAttribute('data-src') || '').filter(Boolean);
    out.push({author: author ? clean(author.innerText) : null, date: date ? clean(date.innerText) : null,
              text: content ? clean(content.innerText) : null, rating, images: imgs});
  }
  return out;
}
"""


async def reviews_via_product_page(product, limit):
    """Last resort: open the product page, use its own review request / DOM."""
    url, pid = product.get("product_url"), product.get("product_id")
    if not url:
        return [], "no_url"
    async with STATE["page_sem"]:
        page = await STATE["context"].new_page()
        captured = []

        async def on_response(resp):
            if "getReviewList" in resp.url:
                try:
                    captured.append(await resp.json())
                except Exception:
                    pass

        page.on("response", on_response)
        try:
            await page.goto(url, wait_until="domcontentloaded", timeout=NAVIGATION_TIMEOUT)
            # 1) API from the product page (right referer + cookies)
            reviews, status = await fetch_reviews_api(page, pid, limit)
            if reviews:
                return reviews, "product-page-api"
            # 2) the page's own review request (it loads when the review block is scrolled into view)
            for _ in range(6):
                if captured:
                    break
                await page.mouse.wheel(0, 1600)
                await page.wait_for_timeout(500)
            await page.wait_for_timeout(300)
            got = []
            for data in captured:
                got.extend(reviews_from_items(find_review_items(data)))
            if got:
                return merge_reviews(got, limit=limit), "product-page-xhr"
            # 3) read rendered DOM
            rows = await page.evaluate(REVIEW_DOM_JS)
            dom = [make_review(r.get("author"), r.get("rating"), r.get("date"), r.get("text"), r.get("images"))
                   for r in rows or []]
            dom = merge_reviews(dom, limit=limit)
            if dom:
                return dom, "product-page-dom"
            return [], f"none-found ({status})"
        except Exception as exc:
            log.warning("product-page reviews failed for %s: %s", url, exc)
            return [], f"error: {exc}"[:120]
        finally:
            await page.close()


async def collect_reviews(products, limit, dbg):
    if not products:
        return
    # listing says "0 reviews" -> nothing to fetch
    todo = [p for p in products if p.get("review_count") != 0 and p.get("product_id")]
    for p in products:
        if p not in todo:
            dbg[p.get("product_id") or p.get("title")] = "skipped (0 reviews in listing)"
    if not todo:
        return

    session = await get_session()
    results = await asyncio.gather(*[fetch_reviews_api(session, p["product_id"], limit) for p in todo],
                                   return_exceptions=True)
    outcome = {}
    for p, r in zip(todo, results):
        outcome[p["product_id"]] = r if isinstance(r, tuple) else (None, f"exception: {r}")

    failed = [p for p in todo if outcome[p["product_id"]][0] is None]

    # Stage 2: everything failed from the home page -> try API from a real product page
    if failed and len(failed) == len(todo):
        first_url = next((p["product_url"] for p in todo if p.get("product_url")), None)
        if first_url:
            async with STATE["page_sem"]:
                tmp = await STATE["context"].new_page()
                try:
                    await tmp.goto(first_url, wait_until="domcontentloaded", timeout=NAVIGATION_TIMEOUT)
                    res2 = await asyncio.gather(*[fetch_reviews_api(tmp, p["product_id"], limit) for p in failed],
                                                return_exceptions=True)
                    for p, r in zip(failed, res2):
                        if isinstance(r, tuple) and r[0] is not None:
                            outcome[p["product_id"]] = (r[0], "api-from-product-page")
                except Exception as exc:
                    log.warning("stage-2 review retry failed: %s", exc)
                finally:
                    await tmp.close()
            failed = [p for p in todo if outcome[p["product_id"]][0] is None]

    # Stage 3: per-product page fallback (only products whose API call failed; only if they should have reviews)
    if failed:
        log.info("reviews: API failed for %d products, using product pages", len(failed))
        res3 = await asyncio.gather(*[reviews_via_product_page(p, limit) for p in failed],
                                    return_exceptions=True)
        for p, r in zip(failed, res3):
            outcome[p["product_id"]] = r if isinstance(r, tuple) else ([], f"exception: {r}")

    got_any = 0
    for p in todo:
        reviews, status = outcome[p["product_id"]]
        dbg[p["product_id"]] = f"{status}: {len(reviews or [])} reviews"
        if reviews:
            got_any += 1
            p["reviews"] = reviews
            if p.get("review_count") is None:
                p["review_count"] = len(reviews)
    log.info("reviews: %d/%d products have reviews", got_any, len(todo))


# ============================================================
# DETAIL PAGES (optional, details=true)
# ============================================================

DETAIL_JS = r"""
() => {
  const clean = s => (s || '').replace(/\s+/g, ' ').trim();
  const out = {};
  for (const s of document.querySelectorAll('script[type="application/ld+json"]')) {
    try {
      const d = JSON.parse(s.textContent);
      for (const o of (Array.isArray(d) ? d : [d])) {
        const t = o && o['@type'];
        if (t === 'Product' || (Array.isArray(t) && t.includes('Product'))) out.ld = o;
      }
    } catch (e) {}
  }
  const q = sels => { for (const sel of sels) { for (const el of document.querySelectorAll(sel)) { const t = clean(el.innerText); if (t && t.length >= 2) return t; } } return null; };
  out.seller = q(['[data-qa-locator="shop-name"]', '[class*="seller-name"]', '[class*="sellerName"]']);
  if (!out.seller) { for (const a of document.querySelectorAll('a[href*="/shop/"], a[href*="/shopview/"], a[href*="/store/"]')) { const t = clean(a.innerText); if (t) { out.seller = t; break; } } }
  out.brand = q(['[data-qa-locator="product-brand"]', '[class*="pdp-product-brand"]', '[class*="brand"]']);
  out.price_text = q(['[data-qa-locator="product-price"]', '[class*="pdp-price_type_normal"]', '[class*="pdp-price"]']);
  out.original_text = q(['[class*="pdp-price_type_deleted"]', 'del']);
  for (const el of document.querySelectorAll('[class*="seller-rating"], [class*="sellerRating"]')) {
    const m = clean(el.innerText).match(/(\d+(?:\.\d+)?)\s*%/);
    if (m) { out.seller_rating = parseFloat(m[1]); break; }
  }
  out.body = clean(document.body ? document.body.innerText : '').slice(0, 30000);
  return out;
}
"""


def apply_detail(product, d):
    ld = d.get("ld") if isinstance(d.get("ld"), dict) else {}
    brand = ld.get("brand")
    if isinstance(brand, dict):
        brand = brand.get("name")
    image = ld.get("image")
    if isinstance(image, list):
        image = image[0] if image else None
    agg = ld.get("aggregateRating") if isinstance(ld.get("aggregateRating"), dict) else {}
    offers = ld.get("offers")
    if isinstance(offers, list):
        offers = offers[0] if offers else None
    offers = offers if isinstance(offers, dict) else {}

    if ld.get("name") and not product.get("title"):
        product["title"] = clean_text(ld["name"])
    for key, value in (("brand", clean_text(brand) or clean_text(d.get("brand"))),
                       ("image", normalize_url(image)), ("seller", clean_text(d.get("seller"))),
                       ("seller_rating", d.get("seller_rating")),
                       ("rating", parse_rating(agg.get("ratingValue"))),
                       ("review_count", parse_review_count(agg.get("reviewCount")))):
        if value is not None:
            product[key] = value

    price = parse_number(offers.get("price"))
    if price is None and d.get("price_text") and re.search(r"Rs|₨", d["price_text"]):
        price = parse_number(d["price_text"])
    if price is not None:
        product["price"] = price
    original = parse_number(d.get("original_text"))
    if original and product.get("price") is not None and original > product["price"]:
        product["original_price"] = original
        product["discount"] = discount_text(product["price"], original)
    if offers.get("priceCurrency"):
        product["currency"] = offers["priceCurrency"]

    body = d.get("body") or ""
    availability = str(offers.get("availability") or "")
    if "OutOfStock" in availability:
        product["availability"], product["in_stock"] = "Out of Stock", False
    elif "InStock" in availability:
        product["availability"], product["in_stock"] = "In Stock", True
    elif any(x in normalize_text(body) for x in ("out of stock", "sold out", "currently unavailable")):
        product["availability"], product["in_stock"] = "Out of Stock", False

    for pattern in (r"Free Shipping", r"Free Delivery", r"Shipping Fee", r"Delivery Fee"):
        m = re.search(pattern, body, re.I)
        if m:
            product["shipping"] = clean_text(body[max(0, m.start() - 20): min(len(body), m.end() + 100)])
            break
    for pattern in (r"Delivery.{0,120}", r"Deliver.{0,120}", r"Arrives.{0,120}", r"Estimated Delivery.{0,120}"):
        m = re.search(pattern, body, re.I)
        if m and len(clean_text(m.group(0)) or "") < 180:
            product["delivery"] = clean_text(m.group(0))
            break


async def enrich_product(product):
    url = product.get("product_url")
    if not url:
        return
    async with STATE["page_sem"]:
        page = await STATE["context"].new_page()
        try:
            await page.goto(url, wait_until="domcontentloaded", timeout=NAVIGATION_TIMEOUT)
            try:
                await page.wait_for_selector('script[type="application/ld+json"], [class*="pdp-price"]',
                                             timeout=8000, state="attached")
            except Exception:
                pass
            apply_detail(product, await page.evaluate(DETAIL_JS))
        except Exception as exc:
            log.warning("detail failed for %s: %s", url, exc)
        finally:
            await page.close()


# ============================================================
# SEARCH ENDPOINT
# ============================================================

@app.get("/api/search")
async def search_products(
    keyword: str = Query(..., min_length=1, description="Product search keyword"),
    limit: int = Query(DEFAULT_LIMIT, ge=1, le=MAX_LIMIT, description="Number of products"),
    reviews: bool = Query(True, description="Include customer reviews"),
    review_limit: int = Query(DEFAULT_REVIEW_LIMIT, ge=1, le=MAX_REVIEWS, description="Max reviews per product"),
    details: bool = Query(False, description="Open each product page for seller_rating/delivery/shipping"),
    debug: bool = Query(False, description="Include review_debug diagnostics"),
):
    keyword = clean_text(keyword)
    if not keyword:
        raise HTTPException(status_code=400, detail="Keyword cannot be empty.")
    search_url = f"{DARAZ_BASE_URL}/catalog/?q={quote(keyword)}"

    cache_key = (keyword.casefold(), limit, reviews, review_limit, details)
    cached = cache_get(cache_key) if not debug else None
    if cached:
        return cached

    dbg: dict = {}
    try:
        products = await search_products_raw(keyword, limit)
        tasks = []
        if reviews:
            tasks.append(collect_reviews(products, review_limit, dbg))
        if details:
            tasks.extend(enrich_product(p) for p in products)
        if tasks:
            outcomes = await asyncio.gather(*tasks, return_exceptions=True)
            for o in outcomes:
                if isinstance(o, Exception):
                    log.error("background task failed: %r", o)
                    dbg["task_error"] = repr(o)
    except Exception as exc:
        log.exception("search failed")
        raise HTTPException(status_code=500, detail={"message": "Search failed.", "error": str(exc)})

    response = {"success": True, "keyword": keyword, "search_url": search_url,
                "count": len(products), "products": products}
    if debug:
        response["review_debug"] = dbg

    # never cache a result where reviews were expected but missing
    reviews_missing = reviews and any(p.get("review_count") and not p["reviews"] for p in products)
    if products and not reviews_missing:
        cache_set(cache_key, response)
    return response


@app.get("/api/debug/reviews")
async def debug_reviews(item_id: str = Query(..., description="Daraz item id (the number after -i in the URL)"),
                        page_no: int = 1, page_size: int = 5):
    """Shows exactly what Daraz's review API returns to this server."""
    page = await get_session()
    url = f"/pdp/review/getReviewList?itemId={item_id}&pageSize={page_size}&filter=0&sort=0&pageNo={page_no}"
    res = await page.evaluate(AJAX_FETCH_JS, url)
    data = (res or {}).get("json")
    items = find_review_items(data) if data is not None else []
    return {"url": url, "http_status": (res or {}).get("status"), "session_page_url": page.url,
            "is_json": data is not None, "review_items_found": len(items),
            "non_json_head": (res or {}).get("head"),
            "json_preview": json.dumps(data)[:2500] if data is not None else None}


# ============================================================
# HEALTH / ROOT
# ============================================================

@app.get("/health")
async def health():
    return {"status": "ok", "service": "Daraz Product Search API", "playwright": True,
            "session_ready": STATE.get("session") is not None, "platform": sys.platform}


@app.get("/")
async def root():
    return {"name": "Daraz Product Search API", "version": "5.1.0", "status": "running",
            "search_endpoint": "/api/search?keyword=iphone&limit=10&reviews=true&review_limit=10&details=false",
            "documentation": "/docs", "health": "/health"}


if __name__ == "__main__":
    import uvicorn

    print("\n" + "=" * 70)
    print("DARAZ PRODUCT SEARCH API  (fast build, reviews fixed)")
    print("=" * 70)
    print("Server: http://127.0.0.1:8000")
    print("Docs:   http://127.0.0.1:8000/docs")
    print("=" * 70 + "\n")
    uvicorn.run(app, host="127.0.0.1", port=8000, reload=False, workers=1)