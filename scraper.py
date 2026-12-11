import os
import re
import json
import requests
from curl_cffi import requests as cffi_requests

API_BASE = "https://ecom.learntraintravel.vip"
ADMIN_TOKEN = os.environ["ADMIN_TOKEN"]

def fetch_price_and_title(url: str, store: str):
    # 1. Tata CLiQ JSON endpoint
    if store == "tatacliq":
        m = re.search(r"p-([a-zA-Z0-9]+)", url)
        if m:
            r = cffi_requests.get(
                f"https://www.tatacliq.com/marketplacewebservices/v2/mpl/products/productDetails/{m.group(1)}?isPwa=true",
                impersonate="chrome",
                timeout=20,
            )
            if r.ok:
                data = r.json()
                price = data.get("winningSellerPrice", {}).get("value") or data.get("mrpPrice", {}).get("value")
                if price:
                    return float(price), data.get("productTitle")

    # 2. Ajio JSON endpoint
    if store == "ajio":
        m = re.search(r"/p/([a-zA-Z0-9_-]+)", url)
        if m:
            r = cffi_requests.get(
                f"https://www.ajio.com/api/p/{m.group(1)}",
                impersonate="chrome",
                headers={"Accept": "application/json", "Referer": url},
                timeout=20,
            )
            if r.ok:
                data = r.json()
                price = (
                    data.get("price", {}).get("value")
                    or data.get("wasPriceData", {}).get("value")
                )
                if price:
                    return float(price), data.get("name")

    # 3. HTML + JSON-LD fallback (Myntra, Flipkart, Ajio)
    r = cffi_requests.get(url, impersonate="chrome", timeout=25)
    html = r.text
    for block in re.findall(r'<script type="application/ld\+json">(.*?)</script>', html, re.S | re.I):
        try:
            obj = json.loads(block)
            prod = next((x for x in obj if x.get("@type") == "Product"), None) if isinstance(obj, list) else (obj if obj.get("@type") == "Product" else None)
            if prod and prod.get("offers"):
                offer = prod["offers"][0] if isinstance(prod["offers"], list) else prod["offers"]
                if offer.get("price"):
                    return float(offer["price"]), prod.get("name")
        except Exception:
            pass

    return None, None

def main():
    resp = requests.get(f"{API_BASE}/api/products", timeout=20)
    resp.raise_for_status()
    listings = resp.json().get("listings", [])

    updates = []
    for item in listings:
        try:
            price, title = fetch_price_and_title(item["url"], item["store"])
            print(f"[{item['store']}] id={item['id']} -> price={price}, title={title}")
            if price and price > 0:
                updates.append({
                    "listing_id": item["id"],
                    "product_id": item["product_id"],
                    "price": price,
                    "title": title,
                })
        except Exception as e:
            print(f"Failed listing {item['id']}: {e}")

    if updates:
        post_res = requests.post(
            f"{API_BASE}/api/prices",
            headers={"Authorization": f"Bearer {ADMIN_TOKEN}", "Content-Type": "application/json"},
            json={"updates": updates},
            timeout=20,
        )
        post_res.raise_for_status()
        print("Uploaded:", post_res.json())

if __name__ == "__main__":
    main()