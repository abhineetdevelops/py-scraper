import os
import re
import json
import time
import random
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse
from zoneinfo import ZoneInfo
import requests
from curl_cffi import requests as cffi_requests

# Load .env locally if present (GitHub Actions injects ADMIN_TOKEN via env)
BASE_DIR = Path(__file__).resolve().parent
env_path = BASE_DIR / ".env"
if env_path.exists():
    for line in env_path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        os.environ.setdefault(key.strip(), val.strip().strip('"').strip("'"))

API_BASE = "https://ecom.learntraintravel.vip"
ADMIN_TOKEN = os.environ["ADMIN_TOKEN"]
IST = ZoneInfo("Asia/Kolkata")

CHROME_HEADLESS = False
CHROME_PROFILE_DIR = BASE_DIR / ".chrome-scraper-profile"

BROWSER_PROFILES = [
    "chrome",
    "safari",
    "firefox",
]


def clean_url(url: str) -> str:
    return url.split("?", 1)[0].strip()


def parse_inr_number(raw) -> float | None:
    if raw is None:
        return None
    if isinstance(raw, (int, float)):
        return float(raw) if raw > 0 else None
    cleaned = re.sub(r"[^\d.]", "", str(raw))
    if not cleaned:
        return None
    try:
        val = float(cleaned)
        return val if val > 0 else None
    except ValueError:
        return None


def extract_price_from_obj(obj):
    if not isinstance(obj, dict):
        return None
    for key in (
        "sellingPrice",
        "discountedPrice",
        "offerPrice",
        "price",
        "value",
        "amount",
        "mrp",
    ):
        val = obj.get(key)
        if isinstance(val, (int, float)) and val > 0:
            return float(val)
        if isinstance(val, str):
            num = parse_inr_number(val)
            if num:
                return num
        if isinstance(val, dict):
            nested = extract_price_from_obj(val)
            if nested:
                return nested
    return None


def parse_json_ld_product(html: str):
    for block in re.findall(
        r'<script[^>]*type=["\']application/ld\+json["\'][^>]*>(.*?)</script>',
        html,
        re.S | re.I,
    ):
        try:
            obj = json.loads(block.strip())
            candidates = obj if isinstance(obj, list) else [obj]
            for entry in candidates:
                if isinstance(entry, dict) and entry.get("@type") == "Product":
                    offers = entry.get("offers")
                    if isinstance(offers, list) and offers:
                        offers = offers[0]
                    raw_price = (
                        (offers.get("price") or offers.get("lowPrice"))
                        if isinstance(offers, dict)
                        else None
                    )
                    price = parse_inr_number(raw_price)
                    if price:
                        return price, entry.get("name")
        except Exception:
            pass
    return None, None


def warmup_ajio_profile(context):
    """Visits Ajio homepages once in the persistent profile to build normal session cookies."""
    marker = CHROME_PROFILE_DIR / ".warmed_up"
    if marker.exists():
        return

    page = context.pages[0] if context.pages else context.new_page()
    for home_url in ("https://www.ajio.com", "https://luxe.ajio.com"):
        try:
            print(f"  [warmup chrome-profile] visiting {home_url}")
            page.goto(home_url, wait_until="domcontentloaded", timeout=35000)
            page.wait_for_timeout(random.randint(3500, 5500))
        except Exception as e:
            print(f"  [warmup chrome-profile] error visiting {home_url}: {e}")

    marker.write_text(datetime.now(IST).isoformat(), encoding="utf-8")


def fetch_via_real_chrome(target_url: str, headless: bool = CHROME_HEADLESS):
    """Uses system Google Chrome with a clean persistent profile and no extra automation CLI flags."""
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("  [debug chrome-profile] playwright is not installed in this Python environment")
        return None, None

    CHROME_PROFILE_DIR.mkdir(parents=True, exist_ok=True)

    try:
        with sync_playwright() as p:
            context = p.chromium.launch_persistent_context(
                user_data_dir=str(CHROME_PROFILE_DIR),
                channel="chrome",
                headless=headless,
                locale="en-IN",
                timezone_id="Asia/Kolkata",
                args=[],
                ignore_default_args=["--enable-automation"],
            )

            warmup_ajio_profile(context)

            page = context.pages[0] if context.pages else context.new_page()
            response = page.goto(target_url, wait_until="domcontentloaded", timeout=35000)
            page.wait_for_timeout(random.randint(3500, 5000))

            status = response.status if response else None
            current_url = page.url
            page_title = page.title()
            html = page.content()
            is_access_denied = "Access Denied" in html or "errors.edgesuite.net" in html

            print(
                f"  [debug chrome-profile] status={status} denied={is_access_denied} "
                f"url={current_url} title={page_title!r}"
            )

            title = None
            try:
                h1_text = page.locator("h1").first.inner_text(timeout=2000).strip()
                if h1_text:
                    title = h1_text
            except Exception:
                pass

            price = None
            if not is_access_denied:
                price, ld_title = parse_json_ld_product(html)
                if not title and ld_title:
                    title = ld_title

                if not price:
                    body_text = page.locator("body").inner_text(timeout=3000)
                    matches = re.findall(r"₹\s*([\d,]+(?:\.\d+)?)", body_text)
                    candidates = [parse_inr_number(m) for m in matches]
                    candidates = [c for c in candidates if c and c >= 50]
                    if candidates:
                        price = min(candidates)

            context.close()
            return price, title
    except Exception as e:
        print(f"  [debug chrome-profile] error for {target_url}: {e}")
        return None, None


def fetch_price_and_title(url: str, store: str, idx: int = 0):
    target_url = clean_url(url)
    parsed = urlparse(target_url)
    origin = (
        f"{parsed.scheme}://{parsed.netloc}"
        if parsed.scheme and parsed.netloc
        else "https://www.ajio.com"
    )

    profile = BROWSER_PROFILES[idx % len(BROWSER_PROFILES)]
    session = cffi_requests.Session(impersonate=profile)
    headers = {
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,application/json,*/*;q=0.8",
        "Accept-Language": "en-IN,en-US;q=0.9,en;q=0.8",
        "Referer": "https://www.google.com/",
    }

    html = ""
    blocked = False

    try:
        # 1. Tata CLiQ JSON endpoint
        if store == "tatacliq":
            m = re.search(r"p-([a-zA-Z0-9]+)", target_url)
            if m:
                r = session.get(
                    f"https://www.tatacliq.com/marketplacewebservices/v2/mpl/products/productDetails/{m.group(1)}?isPwa=true",
                    headers={**headers, "Accept": "application/json"},
                    timeout=20,
                )
                if r.ok:
                    try:
                        data = r.json()
                        price = (
                            parse_inr_number(data.get("winningSellerPrice", {}).get("value"))
                            or parse_inr_number(data.get("mrpPrice", {}).get("value"))
                            or extract_price_from_obj(data)
                        )
                        if price:
                            return price, data.get("productTitle")
                    except Exception:
                        pass

        # 2. Ajio (supports www.ajio.com and luxe.ajio.com)
        if store == "ajio":
            m = re.search(r"/p/([a-zA-Z0-9_-]+)", target_url)
            if m:
                code = m.group(1)
                page_res = session.get(target_url, headers=headers, timeout=25)
                time.sleep(random.uniform(1.5, 3.0))
                api_res = session.get(
                    f"{origin}/api/p/{code}",
                    headers={**headers, "Accept": "application/json", "Referer": target_url},
                    timeout=20,
                )
                if api_res.ok:
                    try:
                        data = api_res.json()
                        title = data.get("name") or data.get("fnlColorVariantData", {}).get("brandName")
                        price = (
                            parse_inr_number(data.get("price", {}).get("value"))
                            or parse_inr_number(data.get("wasPriceData", {}).get("value"))
                            or extract_price_from_obj(data)
                        )
                        if price:
                            return price, title
                    except Exception:
                        pass
                html = page_res.text
                if page_res.status_code in (403, 429) or api_res.status_code in (403, 429):
                    blocked = True
                print(
                    f"  [debug ajio] profile={profile} page_status={page_res.status_code} "
                    f"api_status={api_res.status_code} len={len(html)} url={target_url}"
                )
            else:
                r = session.get(target_url, headers=headers, timeout=25)
                html = r.text
                if r.status_code in (403, 429):
                    blocked = True

        # 3. Myntra, Flipkart & general HTML
        else:
            r = session.get(target_url, headers=headers, timeout=25)
            html = r.text
            if r.status_code in (403, 429) or "Site Maintenance" in html or len(html) < 2000:
                blocked = True
                print(
                    f"  [debug {store}] profile={profile} status={r.status_code} "
                    f"len={len(html)} url={target_url} snippet={html[:200]!r}"
                )

        # 4. JSON-LD Product schema
        price, title = parse_json_ld_product(html)
        if price:
            return price, title

        # 5. Myntra embedded state fallback
        if store == "myntra":
            m_myx = re.search(r"window\.__myx\s*=\s*(\{.*?\})\s*</script>", html, re.S)
            if m_myx:
                try:
                    myx = json.loads(m_myx.group(1))
                    pdp = myx.get("pdpData") or {}
                    price = (
                        parse_inr_number((pdp.get("price") or {}).get("discounted"))
                        or parse_inr_number((pdp.get("price") or {}).get("mrp"))
                        or extract_price_from_obj(pdp)
                    )
                    if price:
                        return price, pdp.get("name") or pdp.get("title")
                except Exception:
                    pass

        # 6. Persistent Chrome fallback when blocked or unparsed
        if blocked or store in ("ajio", "myntra"):
            print(f"  [fallback chrome-profile] opening {target_url} (headless={CHROME_HEADLESS})")
            ch_price, ch_title = fetch_via_real_chrome(target_url, headless=CHROME_HEADLESS)
            if ch_price:
                return ch_price, ch_title

        return None, None
    finally:
        session.close()


def main():
    today_ist = datetime.now(IST).strftime("%Y-%m-%d")
    resp = requests.get(f"{API_BASE}/api/products", timeout=20)
    print(f"GET /api/products -> {resp.status_code} (today IST: {today_ist})")
    resp.raise_for_status()

    payload = resp.json()
    listings = payload.get("listings", [])
    history = payload.get("history", [])

    fetched_today = {
        row["listing_id"]
        for row in history
        if row.get("date") == today_ist and (row.get("price") or 0) > 0
    }

    print(f"Found {len(listings)} active listings ({len(fetched_today)} already fetched today)")

    updates = []
    for idx, item in enumerate(listings):
        cleaned = clean_url(item["url"])

        if item["id"] in fetched_today:
            # print(f"[{item['store']}] id={item['id']} -> skipped (already fetched on {today_ist})")
            continue

        try:
            price, title = fetch_price_and_title(cleaned, item["store"], idx)
            if price and price > 0:
                print(f"[{item['store']}] id={item['id']} -> price={price}, title={title}")
                updates.append(
                    {
                        "listing_id": item["id"],
                        "product_id": item["product_id"],
                        "price": price,
                        "title": title,
                    }
                )
            else:
                print(f"[{item['store']}] id={item['id']} -> price=None, title={title} | url={cleaned}")
        except Exception as e:
            print(f"Failed listing {item['id']} | url={cleaned}: {e}")

        time.sleep(random.uniform(3.0, 6.0))

    if updates:
        post_res = requests.post(
            f"{API_BASE}/api/prices",
            headers={
                "Authorization": f"Bearer {ADMIN_TOKEN}",
                "Content-Type": "application/json",
            },
            json={"updates": updates},
            timeout=20,
        )
        print("POST /api/prices response:", post_res.status_code, post_res.text)
        post_res.raise_for_status()
        print("Uploaded:", post_res.json())
    else:
        print("No new valid prices extracted to upload.")


if __name__ == "__main__":
    main()