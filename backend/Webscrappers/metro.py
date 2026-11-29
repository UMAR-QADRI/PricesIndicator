# metro.py
# Metro Online (metro-online.pk) scraper: FastAPI + Playwright + BeautifulSoup
# Version: 1.0.0  (same output attributes as priceoye.py)
#
# NOTE: metro-online.pk is a JavaScript app (content is rendered in the browser),
# so this scraper combines the rendered DOM with the JSON the site loads in the
# background. Prices on Metro can depend on the selected city/store.
#
# Install:
#   pip install fastapi uvicorn playwright beautifulsoup4
#   playwright install chromium
# Run:
#   python metro.py

import sys
import asyncio
if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())

import json
import re
from decimal import Decimal, InvalidOperation, ROUND_DOWN
from urllib.parse import urljoin, urlparse, urlencode, urlunparse

from bs4 import BeautifulSoup
from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from playwright.async_api import async_playwright, TimeoutError as PlaywrightTimeoutError

try:
    from Webscrappers._timeouts import navigation_timeout_ms
except ModuleNotFoundError:
    from _timeouts import navigation_timeout_ms

BASE_URL = "https://www.metro-online.pk"
PLATFORM = "metro"
NAVIGATION_TIMEOUT = navigation_timeout_ms()
MAX_SCROLLS = 30
MAX_CONCURRENT_PRODUCTS = 4
MAX_REVIEWS = 100
USER_AGENT = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36")

app = FastAPI(title="Metro Online Product Scraper", version="1.0.0")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_credentials=False,
                   allow_methods=["*"], allow_headers=["*"])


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
    url = urljoin(BASE_URL + "/", str(url).strip())
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or parsed.netloc.lower() not in ("metro-online.pk", "www.metro-online.pk"):
        return None
    return urlunparse(("https", "www.metro-online.pk", parsed.path.rstrip("/") or "/", "", "", ""))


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


def find_product_schema(soup):
    for obj in extract_json_objects(soup):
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


# --------- Product dicts found in the site's own background JSON (API) ---------
NAME_KEYS = ("product_name", "productName", "name", "title")
PRICE_KEYS = ("sale_price", "salePrice", "special_price", "discounted_price", "discountedPrice", "final_price", "price")
ORIG_KEYS = ("regular_price", "regularPrice", "original_price", "originalPrice", "compare_at_price", "mrp", "price")
IMAGE_KEYS = ("image", "imageUrl", "image_url", "thumbnail", "thumb", "featured_image", "images")


def first_key(obj, keys):
    for key in keys:
        if obj.get(key) not in (None, "", [], {}):
            return obj.get(key)
    return None


def json_product_fields(obj):
    """Map one JSON dict that looks like a product onto our field names."""
    name = first_key(obj, NAME_KEYS)
    if not isinstance(name, str):
        return None
    current = price_to_integer(first_key(obj, PRICE_KEYS))
    if current is None:
        return None
    original = None
    for key in ORIG_KEYS:
        value = price_to_integer(obj.get(key))
        if value is not None and value > current:
            original = value
            break
    image = first_key(obj, IMAGE_KEYS)
    if isinstance(image, list):
        image = image[0] if image else None
    if isinstance(image, dict):
        image = image.get("url") or image.get("src") or image.get("path")
    brand = obj.get("brand") or obj.get("brand_name") or obj.get("brandName") or obj.get("manufacturer")
    if isinstance(brand, dict):
        brand = brand.get("name")
    stock = obj.get("availability") or obj.get("stock_status") or obj.get("in_stock") or obj.get("inStock")
    if isinstance(stock, bool):
        stock = "In Stock" if stock else "Out Of Stock"
    return {"title": clean_text(name), "price": current, "original_price": original,
            "image": image if isinstance(image, str) else None,
            "sku": clean_text(obj.get("sku") or obj.get("product_code") or obj.get("code") or obj.get("barcode")),
            "brand": clean_text(brand) if isinstance(brand, str) else None,
            "availability": clean_text(stock) if stock is not None else None,
            "description": clean_text(obj.get("description") or obj.get("short_description"))}


def match_json_product(objects, title):
    if not title:
        return None
    wanted = re.sub(r"\W+", " ", title).strip().casefold()
    for obj in objects:
        if not isinstance(obj, dict):
            continue
        fields = json_product_fields(obj)
        if fields and fields["title"]:
            got = re.sub(r"\W+", " ", fields["title"]).strip().casefold()
            if got == wanted or (len(wanted) > 8 and (wanted in got or got in wanted)):
                return fields
    return None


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
    author_node = node.select_one('[itemprop="author"], [class*="reviewer"], [class*="review-author"], [class*="author"], [class*="user-name"]')
    rating_node = node.select_one('[itemprop="ratingValue"], [data-rating], [class*="rating"], [aria-label*="star" i]')
    date_node = node.select_one("time, [itemprop='datePublished'], [class*='date']")
    body_node = node.select_one('[itemprop="reviewBody"], [class*="review-text"], [class*="review-content"], [class*="comment"], p')
    rating = None
    if rating_node:
        rating = number_value(rating_node.get("content") or rating_node.get("data-rating") or rating_node.get("aria-label"))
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
    for selector in ("[itemprop='review']", "[class*='review-item']", "[class*='review-card']", "[class*='customer-review']"):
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
def is_product_link(href):
    path = urlparse(href or "").path.lower()
    return "/detail/" in path or "/product/" in path or "/products/" in path


def extract_search_products(html, page_url, keyword=None):
    """Find product cards by their product links; climb to the card that holds a price."""
    soup = BeautifulSoup(html, "html.parser")
    found = {}
    normalized = clean_text(keyword).casefold() if keyword else None
    for link in soup.select("a[href]"):
        url = clean_url(urljoin(page_url, link.get("href", "")))
        if not url or not is_product_link(url) or url in found:
            continue
        card = link
        for _ in range(6):
            if rs_amounts(card.get_text(" ", strip=True)):
                break
            if card.parent is None:
                break
            card = card.parent
        if not rs_amounts(card.get_text(" ", strip=True)):
            continue
        title_node = card.select_one("h1, h2, h3, h4, [class*='title'], [class*='name']")
        title = clean_text(title_node.get_text(" ", strip=True) if title_node else link.get("title") or link.get_text(" ", strip=True))
        if not title:
            img_node = card.select_one("img[alt]")
            title = clean_text(img_node.get("alt")) if img_node else None
        if not title or (normalized and not all(w in title.casefold() for w in normalized.split())):
            continue
        price, original = prices_from_node(card)
        img = card.select_one("img")
        image = absolute_image_url(img.get("data-src") or img.get("srcset", "").split(" ")[0] or img.get("src"), page_url) if img else None
        found[url] = {"url": url, "title": title, "price": price, "original_price": original,
                      "discount": extract_discount(card) or calculate_discount(price, original), "image": image}
    return list(found.values())


async def dismiss_popups(page):
    """Close location/cookie/ad popups if they appear."""
    for selector in ("button[aria-label*='close' i]", "button:has-text('Close')", "button:has-text('Accept')",
                     "button:has-text('Got it')", "button:has-text('OK')", "[class*='modal'] button[class*='close']"):
        try:
            loc = page.locator(selector).first
            if await loc.count() and await loc.is_visible(timeout=250):
                await loc.click(timeout=1500)
                await page.wait_for_timeout(300)
        except Exception:
            continue


async def submit_site_search(page, keyword):
    for selector in ('input[type="search"]', 'input[name="search"]', 'input[name="q"]',
                     'input[placeholder*="search" i]', 'input[aria-label*="search" i]'):
        try:
            field = page.locator(selector).first
            if not await field.is_visible(timeout=1000):
                continue
            await field.click(timeout=2000)
            await field.fill(keyword, timeout=3000)
            await field.press("Enter", timeout=3000)
            try:
                await page.wait_for_load_state("networkidle", timeout=10000)
            except PlaywrightTimeoutError:
                pass
            await page.wait_for_timeout(1500)
            return True
        except Exception:
            continue
    return False


async def scroll_collect(page, keyword, limit, found):
    """Infinite scroll / Load More until enough products or no growth."""
    stalled = 0
    for _ in range(MAX_SCROLLS):
        before = len(found)
        for item in extract_search_products(await page.content(), page.url, keyword):
            found.setdefault(item["url"], item)
        if len(found) >= limit:
            break
        clicked = False
        for selector in ("button:has-text('Load More')", "button:has-text('Show More')", "button:has-text('View More')",
                         "a:has-text('Load More')", "a[rel='next']", "button[aria-label*='next' i]"):
            try:
                loc = page.locator(selector).first
                if await loc.count() and await loc.is_visible(timeout=300) and await loc.is_enabled():
                    await loc.scroll_into_view_if_needed(timeout=1500)
                    await loc.click(timeout=2500)
                    clicked = True
                    break
            except Exception:
                continue
        if not clicked:
            try:
                await page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
            except Exception:
                break
        await page.wait_for_timeout(1200)
        stalled = stalled + 1 if len(found) == before else 0
        if stalled >= 3:
            break


async def new_context(browser):
    return await browser.new_context(locale="en-PK", user_agent=USER_AGENT, viewport={"width": 1365, "height": 900})


async def scrape_search_pages(browser, keyword, limit):
    context = await new_context(browser)
    page, found = await context.new_page(), {}
    try:
        await page.goto(BASE_URL, wait_until="domcontentloaded", timeout=NAVIGATION_TIMEOUT)
        try:
            await page.wait_for_load_state("networkidle", timeout=8000)
        except PlaywrightTimeoutError:
            pass
        await page.wait_for_timeout(1000)
        await dismiss_popups(page)
        await submit_site_search(page, keyword)
        await scroll_collect(page, keyword, limit, found)
        if not found:
            for candidate in (f"{BASE_URL}/search/{keyword}", f"{BASE_URL}/search?{urlencode({'q': keyword})}",
                              f"{BASE_URL}/search?{urlencode({'keyword': keyword})}"):
                try:
                    await page.goto(candidate, wait_until="domcontentloaded", timeout=NAVIGATION_TIMEOUT)
                    try:
                        await page.wait_for_load_state("networkidle", timeout=8000)
                    except PlaywrightTimeoutError:
                        pass
                    await page.wait_for_timeout(1000)
                    await dismiss_popups(page)
                    await scroll_collect(page, keyword, limit, found)
                    if found:
                        break
                except Exception:
                    continue
        return list(found.values())[:limit]
    finally:
        await context.close()


# ---------------------------- Product scraping -----------------------------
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


async def scrape_product(browser, item, semaphore):
    async with semaphore:
        url = clean_url(item.get("url"))
        if not url:
            return None
        context = await new_context(browser)
        page = await context.new_page()
        product = empty_product(url, item.get("title"))
        captured_json = []

        async def capture_response(response):
            try:
                if "json" not in response.headers.get("content-type", "").lower():
                    return
                low = response.url.lower()
                if any(x in low for x in ("analytics", "google", "facebook", "pixel", "tracking", "hotjar", "clarity")):
                    return
                if response.status < 200 or response.status >= 300 or len(captured_json) >= 2000:
                    return
                captured_json.extend(walk_json(await response.json()))
            except Exception:
                pass

        page.on("response", lambda response: asyncio.create_task(capture_response(response)))
        try:
            await page.goto(url, wait_until="domcontentloaded", timeout=NAVIGATION_TIMEOUT)
            try:
                await page.wait_for_load_state("networkidle", timeout=8000)
            except PlaywrightTimeoutError:
                pass
            await page.wait_for_timeout(1000)
            await dismiss_popups(page)
            soup = BeautifulSoup(await page.content(), "html.parser")
            schema = find_product_schema(soup)

            h1 = soup.select_one("h1")
            title = clean_text((h1.get_text(" ", strip=True) if h1 else None) or schema.get("name") or item.get("title"))
            product["title"] = title
            api = match_json_product(captured_json + extract_json_objects(soup, embedded=True), title) or {}

            # Price block: nearest ancestor of the <h1> that contains a price.
            block = h1
            for _ in range(6):
                if block is None or rs_amounts(block.get_text(" ", strip=True)):
                    break
                block = block.parent
            block = block or soup
            dom_price, dom_original = prices_from_node(block)

            current = api.get("price") or schema_price(schema) or dom_price or item.get("price")
            original = api.get("original_price") or (dom_original if dom_original and current and dom_original > current else None) \
                or item.get("original_price")
            if original is not None and current is not None and original <= current:
                original = None
            product["price"], product["original_price"] = current, original
            product["discount"] = extract_discount(block) or calculate_discount(current, original) or item.get("discount")

            product["image"] = absolute_image_url(api.get("image"), url) or extract_image(soup, url, schema) or item.get("image")
            product["sku"] = clean_text(schema.get("sku") or schema.get("productID")) or api.get("sku")
            product["brand"] = schema_brand(schema) or api.get("brand")
            availability = get_offer(schema).get("availability")
            if availability:
                product["availability"] = str(availability).rsplit("/", 1)[-1].replace("_", " ")
            else:
                product["availability"] = api.get("availability")
                if not product["availability"]:
                    body = soup.get_text(" ", strip=True).lower()
                    if "out of stock" in body or "sold out" in body:
                        product["availability"] = "Out Of Stock"
                    elif "add to cart" in body:
                        product["availability"] = "In Stock"

            desc_node = soup.select_one('[itemprop="description"], [class*="description"], #description')
            product["description"] = (clean_text(desc_node.get_text(" ", strip=True)) if desc_node else None) \
                or clean_text(schema.get("description")) or api.get("description")

            rating, count = schema_rating(schema)
            page_rating, page_count = extract_overall_rating(soup)
            product["rating"] = rating if rating is not None else page_rating
            product["review_count"] = count if count is not None else page_count

            reviews = merge_reviews(extract_dom_reviews(soup, url),
                                    extract_reviews_from_json(extract_json_objects(soup) + captured_json, url))
            product["reviews"] = reviews[:MAX_REVIEWS]
            if product["review_count"] is None and product["reviews"]:
                product["review_count"] = len(product["reviews"])
            product["url"], product["currency"] = url, "PKR"
        except Exception as exc:
            product["_error"] = str(exc)
        finally:
            await context.close()
        return product


# --------------------------------- API -------------------------------------
@app.get("/")
async def home():
    return {"name": "Metro Online Product Scraper", "version": "1.0.0", "status": "running",
            "endpoints": {"search": "/api/search?keyword=milk&limit=10",
                          "product": "/api/product?url=https://www.metro-online.pk/detail/..."}}


@app.get("/api/search")
async def search_products(keyword: str = Query(..., min_length=1), limit: int = Query(10, ge=1, le=100)):
    keyword = clean_text(keyword)
    if not keyword:
        raise HTTPException(400, "Keyword cannot be empty.")
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(headless=True)
        try:
            items = await scrape_search_pages(browser, keyword, limit)
            semaphore = asyncio.Semaphore(MAX_CONCURRENT_PRODUCTS)
            results = await asyncio.gather(*[scrape_product(browser, item, semaphore) for item in items], return_exceptions=True)
            products = []
            for index, result in enumerate(results):
                if isinstance(result, Exception) or not result:
                    item = items[index]
                    fallback = empty_product(item.get("url"), item.get("title"))
                    for key in ("price", "original_price", "discount", "image"):
                        fallback[key] = item.get(key)
                    products.append(fallback)
                else:
                    result.pop("_error", None)
                    products.append(result)
            return {"keyword": keyword, "requested_limit": limit, "count": len(products), "products": products}
        finally:
            await browser.close()


@app.get("/api/product")
async def get_product(url: str = Query(None), handle: str = Query(None)):
    target = url or (urljoin(BASE_URL + "/", handle.strip("/")) if handle else None)
    if not target:
        raise HTTPException(400, "Provide either url or handle.")
    target = clean_url(target)
    if not target:
        raise HTTPException(400, "Invalid URL. Use a metro-online.pk product URL.")
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(headless=True)
        try:
            product = await scrape_product(browser, {"url": target}, asyncio.Semaphore(1))
            if not product:
                raise HTTPException(404, "Could not scrape this product.")
            product.pop("_error", None)
            return product
        finally:
            await browser.close()


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=8000, reload=False, workers=1)