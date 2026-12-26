import base64
import os
from pathlib import Path
import requests
from google import genai
from google.genai import types

SEARCH_QUERY = "baseball card lot auto"
MAX_TOTAL_PRICE = 60.00
SEEN_FILE = Path("seen_ids.txt")


def get_ebay_token() -> str:
    creds = f"{os.environ['EBAY_CLIENT_ID']}:{os.environ['EBAY_CLIENT_SECRET']}"
    encoded = base64.b64encode(creds.encode()).decode()
    resp = requests.post(
        "https://ebay.com",
        headers={
            "Authorization": f"Basic {encoded}",
            "Content-Type": "application/x-www-form-urlencoded",
        },
        data={
            "grant_type": "client_credentials",
            "scope": "https://ebay.com",
        },
        timeout=20,
    )
    resp.raise_for_status()
    return resp.json()["access_token"]


def fetch_lots(token: str) -> list[dict]:
    resp = requests.get(
        "https://ebay.com",
        headers={
            "Authorization": f"Bearer {token}",
            "X-EBAY-C-MARKETPLACE-ID": "EBAY_US",
        },
        params={
            "q": SEARCH_QUERY,
            "filter": f"buyingOptions:{{FIXED_PRICE}},price:[1..{MAX_TOTAL_PRICE}]",
            "sort": "newlyListed",
            "limit": 15,
        },
        timeout=20,
    )
    resp.raise_for_status()
    return resp.json().get("itemSummaries", [])


def total_price(item: dict) -> float:
    price = float(item.get("price", {}).get("value", 0))
    shipping_opts = item.get("shippingOptions") or []
    shipping = float(shipping_opts[0].get("shippingCost", {}).get("value", 0)) if shipping_opts else 0.0
    return round(price + shipping, 2)


def review_with_gemini(client: genai.Client, item: dict, cost: float) -> str:
    parts: list = [
        (
            f"Title: {item.get('title', '')}\n"
            f"Total price with shipping: ${cost:.2f}\n"
            "Check for autographs or numbered cards worth flipping after eBay fees and shipping. "
            "Ignore $20 non-autographed singles. Reply starting with BUY or PASS, followed by one short sentence."
        )
    ]
    image_urls = []
    if item.get("image", {}).get("imageUrl"):
        image_urls.append(item["image"]["imageUrl"])
    for extra in item.get("additionalImages") or []:
        if extra.get("imageUrl"):
            image_urls.append(extra["imageUrl"])

    for url in image_urls[:3]:
        img_resp = requests.get(url, timeout=15)
        if img_resp.ok:
            parts.append(types.Part.from_bytes(data=img_resp.content, mime_type="image/jpeg"))

    response = client.models.generate_content(
        model="gemini-3.5-flash-lite",
        contents=parts,
    )
    return (response.text or "").strip()


def main() -> None:
    seen = set(SEEN_FILE.read_text().splitlines()) if SEEN_FILE.exists() else set()
    client = genai.Client(api_key=os.environ["GEMINI_API_KEY"])
    webhook = os.environ["DISCORD_WEBHOOK_URL"]

    if os.environ.get("EBAY_CLIENT_ID") and os.environ.get("EBAY_CLIENT_SECRET"):
        items = fetch_lots(get_ebay_token())
    else:
        items = [
            {
                "itemId": "test-lot-1",
                "title": "Lot of 12 Baseball Cards Rookie Auto /50 Topps Chrome",
                "price": {"value": "25.00"},
                "shippingOptions": [{"shippingCost": {"value": "5.00"}}],
                "itemWebUrl": "https://ebay.com",
            }
        ]

    for item in items:
        item_id = item.get("itemId", "")
        if not item_id or item_id in seen:
            continue
        seen.add(item_id)

        cost = total_price(item)
        if cost > MAX_TOTAL_PRICE:
            continue

        verdict = review_with_gemini(client, item, cost)
        if verdict.upper().startswith("BUY") or item_id.startswith("test-"):
            requests.post(
                webhook,
                json={"content": f"**${cost:.2f}** — {item.get('title')}\n{verdict}\n{item.get('itemWebUrl')}"},
                timeout=15,
            )

    SEEN_FILE.write_text("\n".join(sorted(seen)))


if __name__ == "__main__":
    main()
