import os
import re
import json
import requests
from curl_cffi import requests as cffi_requests

API_BASE = "https://ecom.learntraintravel.vip"
ADMIN_TOKEN = os.environ["ADMIN_TOKEN"]

def extract_price_from_obj(obj):
    if not isinstance(obj, dict):
        return None
    for key in ("sellingPrice", "discountedPrice", "offerPrice", "price", "value", "amount", "mrp"):
        val = obj.get(key)
        if isinstance(val, (int, float)) and val > 0:
            return float(val)
        if isinstance(val, dict):
            nested = extract_price_from_obj(val)
            if nested:
                return nested
    return None

def fetch_price_and_title(url: str, store: str):
    session = cffi_requests.Session(impersonate="chrome")
    headers = {
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,application/json,*/*;q=0.8",
        "Accept-Language": "en-IN,en-US;q=0.9,en;q=0.8",
        "Referer": "https://www.google.com/",
    }

    # 1. Ajio: visit product page first to establish cookies, then call /api/p/<code_or_id>
    if store == "ajio":
        m = re.search(r"/p/([a-zA-Z0-9_-]+)", url)
        if m:
            code = m.group(1)
            page_res = session.get(url, headers=headers, timeout=25)
            api_res = session.get(
                f"https://www.ajio.com/api/p/{code}",
                headers={**headers, "Accept": "application/json", "Referer": url},
                timeout=20,
            )
            if api_res.ok:
                try:
                    data = api_res.json()
                    title = data.get("name") or data.get("fnlColorVariantData", {}).get("brandName")
                    price = (
                        data.get("price", {}).get("value")
                        or data.get("wasPriceData", {}).get("value")
                        or extract_price_from_obj(data)
                    )
                    if price:
                        return float(price), title
                except Exception:
                    pass
            html = page_res.text
            print(f"  [debug ajio] page_status={page_res.status_code} api_status={api_res.status_code} len={len(html)}")
        else:
            html = session.get(url, headers=headers, timeout=25).text

    # 2. Myntra & others: fetch HTML
    else:
        r = session.get(url, headers=headers, timeout=25)
        html = r.text
        if "<script" not in html.lower() or len(html) < 2000:
            print(f"  [debug {store}] status={r.status_code} len={len(html)} snippet={html[:200]!r}")

    # 3. Parse JSON-LD Product schema
    for block in re.findall(r'<script[^>]*type=["\']application/ld\+json["\'][^>]*>(.*?)</script>', html, re.S | re.I):
        try:
            obj = json.loads(block.strip())
            candidates = obj if isinstance(obj, list) else [obj]
            for entry in candidates:
                if isinstance(entry, dict) and entry.get("@type") == "Product":
                    offers = entry.get("offers")
                    if isinstance(offers, list) and offers:
                        offers = offers[0]
                    price = offers.get("price") or offers.get("lowPrice") if isinstance(offers, dict) else None
                    if price:
                        return float(price), entry.get("name")
        except Exception:
            pass

    # 4. Myntra embedded state fallback
    if store == "myntra":
        m_myx = re.search(r"window\.__myx\s*=\s*(\{.*?\})\s*</script>", html, re.S)
        if m_myx:
            try:
                myx = json.loads(m_myx.group(1))
                pdp = myx.get("pdpData") or {}
                price = (
                    (pdp.get("price") or {}).get("discounted")
                    or (pdp.get("price") or {}).get("mrp")
                    or extract_price_from_obj(pdp)
                )
                if price:
                    return float(price), pdp.get("name") or pdp.get("title")
            except Exception:
                pass

    return None, None