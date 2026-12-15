"""Public Mosbat-e Sabz Store API. Prices are integer Toman."""

from html import unescape
from typing import Annotated, Any, Literal

from pydantic import Field

from .http import BASE, ApiError, api, get
from .registry import tool

PRODUCTS = "/wp-json/wc/store/v1/products"
Id = Annotated[int, Field(ge=1, le=2147483647)]
Query = Annotated[str | None, Field(pattern=r"\S", max_length=100, description="Word or model, e.g. شامپو.")]
Page = Annotated[int, Field(ge=1, le=500, description="Store page number, starting at 1.")]
Limit = Annotated[int, Field(ge=1, le=20, description="Results per page.")]
DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")
SORTS = {
    "newest": ("date", "desc"),
    "popular": ("popularity", "desc"),
    "cheapest": ("price", "asc"),
    "highest_price": ("price", "desc"),
}


def _text(value: str) -> str:
    return unescape(value).translate(DIGITS).strip()


def _url(value: str) -> str:
    if not value.startswith(BASE + "/"):
        raise ApiError("Unexpected product or category URL.")
    return value


async def _list(path: str, params: dict[str, Any]) -> tuple[list[dict], dict]:
    response = await get(path, params)
    try:
        rows = response.json()
    except ValueError as exc:
        raise ApiError("Expected a JSON catalog response.") from exc
    if not isinstance(rows, list) or any(not isinstance(p, dict) or not p.get("id") for p in rows):
        raise ApiError("The store returned an unexpected catalog response.")
    totals = {}
    for header, key in (("x-wp-total", "site_total"), ("x-wp-totalpages", "site_pages")):
        value = response.headers.get(header, "")
        if value.isdigit():
            totals[key] = int(value)
    return rows, totals


def _amount(value: Any) -> int:
    if value is None or value == "":
        return 0
    digits = str(value)
    if not digits.isdecimal() or len(digits) > 20:
        raise ApiError("Expected an unsigned integer price in the store's minor units.")
    return int(digits)


def _prices(item: dict) -> dict:
    raw = item.get("prices") or {}
    if raw.get("currency_code") != "IRT" or raw.get("currency_minor_unit") != 0:
        raise ApiError("Unexpected store currency or precision. Check the product page.")
    available = item.get("is_in_stock") is True and item.get("is_purchasable") is True
    amount = _amount(raw.get("price"))
    original = _amount(raw.get("regular_price"))
    prices: dict[str, Any] = {
        "in_stock": available,
        "final_price": amount if available and amount > 0 else None,
        "price": original or None,
        "on_sale": item.get("on_sale", available and 0 < amount < original) is True,
    }
    if bounds := raw.get("price_range"):
        # The lowest listed amount may belong to a sold-out size.
        prices.update(
            {"final_price": None, "price_range": [_amount(bounds["min_amount"]), _amount(bounds["max_amount"])]}
        )
    return prices


def _card(item: dict) -> dict:
    count = item.get("review_count") or 0
    return {
        "id": item["id"],
        "title": _text(item["name"]),
        "url": _url(item["permalink"]),
        **_prices(item),
        "rating": float(item["average_rating"]) if count else None,
        "review_count": count,
    }


def _detail(item: dict) -> dict:
    attrs = {
        _text(a["name"]): [_text(t["name"]) for t in a["terms"][:12]]
        for a in item.get("attributes") or []
        if a.get("terms")
        and a.get("taxonomy")
        in {
            "pa_brand",
            "pa_forme-mahsul",
            "pa_meghdar",
            "pa_noe-hafeze",
            "pa_jense-mahfaze",
            "pa_keshvare-tolid",
            "pa_sherkate-tolid",
            "pa_rayehe",
        }
    }
    return {
        **_card(item),
        "sku": item.get("sku") or None,
        "brands": [_text(b["name"]) for b in item.get("brands") or []] or attrs.get("برند", []),
        "categories": [{"id": c["id"], "name": _text(c["name"])} for c in item.get("categories") or []],
        "attributes": attrs,
    }


async def _variants(rows: list[dict]) -> dict[int, list[dict]]:
    ids = [str(v["id"]) for row in rows for v in row.get("variations") or []]
    if not ids:
        return {}
    if len(ids) > 200:
        raise ApiError("Too many package sizes. Reduce the number of products.")
    by_id = {}
    for start in range(0, len(ids), 50):
        batch = ids[start : start + 50]
        variants, _ = await _list(PRODUCTS, {"include": ",".join(batch), "type": "variation", "per_page": len(batch)})
        by_id.update({v["id"]: v for v in variants})
    return {
        row["id"]: [
            {
                "id": v["id"],
                "options": {_text(a["name"]): _text(a["value"]) for a in v["attributes"]},
                **_prices(offer),
            }
            for v in row.get("variations") or []
            if (offer := by_id.get(v["id"])) and offer.get("parent") == row["id"]
        ]
        for row in rows
        if row.get("variations")
    }


def _choose(card: dict, item: dict, variants: list[dict], min_price: int | None = None, on_sale: bool = False) -> None:
    matched = {v["id"] for v in variants}
    missing = [v["id"] for v in item["variations"] if v["id"] not in matched]
    available = [
        v
        for v in variants
        if v["final_price"] and v["final_price"] >= (min_price or 0) and (not on_sale or v["on_sale"])
    ]
    best = min(available, key=lambda v: v["final_price"], default={})
    card.update(
        variant_id=best.get("id"),
        price=best.get("price"),
        final_price=best.get("final_price"),
        in_stock=None if missing and not best else bool(best),
        on_sale=best.get("on_sale", False),
        variants_complete=not missing,
        missing_variant_ids=missing,
    )


@tool("Search Mosbat-e Sabz")
async def msz_search(
    query: Query = None,
    category_id: Annotated[
        int | None, Field(ge=1, le=2147483647, description="Category from msz_categories, e.g. 4604.")
    ] = None,
    in_stock_only: Annotated[bool, Field(description="Keep available offers only.")] = True,
    on_sale: Annotated[bool, Field(description="Require a store discount.")] = False,
    sort: Annotated[
        Literal["newest", "popular", "cheapest", "highest_price"], Field(description="Store sort order.")
    ] = "newest",
    min_price: Annotated[int | None, Field(ge=0, description="Lower bound in Toman.")] = None,
    max_price: Annotated[int | None, Field(ge=1, description="Upper bound in Toman.")] = None,
    page: Page = 1,
    limit: Limit = 8,
) -> dict:
    """Search Mosbat-e Sabz by keyword or category with optional stock, discount and price filters.

    Pass IDs to msz_product or msz_compare. Site totals precede local checks. Budget filters exclude offers without a confirmed price.
    For incomplete_product_ids, only the matched offers were checked. See missing_variant_ids on each partial result.
    """
    if not query and category_id is None:
        raise ApiError("Provide a search keyword or category_id.")
    if min_price is not None and max_price is not None and min_price > max_price:
        raise ApiError("min_price cannot exceed max_price.")
    orderby, order = SORTS[sort]
    params: dict[str, Any] = {"page": page, "per_page": limit, "orderby": orderby, "order": order}
    for key, value in (
        ("search", query.strip() if query else None),
        ("category", category_id),
        ("min_price", min_price),
        ("max_price", max_price),
    ):
        if value is not None:
            params[key] = value
    if in_stock_only:
        params["stock_status"] = "instock"
    if on_sale:
        params["on_sale"] = "true"
    rows, totals = await _list(PRODUCTS, params)
    variants = await _variants(rows[:limit])
    products = []
    incomplete = []
    for row in rows[:limit]:
        card = _card(row)
        if row["id"] in variants:
            _choose(card, row, variants[row["id"]], min_price, on_sale)
            if not card["variants_complete"]:
                incomplete.append(row["id"])
        if (in_stock_only and not card["in_stock"]) or (on_sale and not card["on_sale"]):
            continue
        price = card["final_price"]
        if min_price is not None and (price is None or price < min_price):
            continue
        if max_price is not None and (price is None or price > max_price):
            continue
        products.append(card)
    if sort in {"cheapest", "highest_price"}:
        sign = 1 if sort == "cheapest" else -1
        products.sort(key=lambda p: sign * p["final_price"] if p["final_price"] else float("inf"))
    return {"page": page, **totals, "products": products, "incomplete_product_ids": incomplete}


@tool("Find Mosbat-e Sabz categories")
async def msz_categories(query: Query = None, page: Page = 1, limit: Limit = 10) -> dict:
    """List matching categories and catalog counts for use in msz_search."""
    params: dict[str, Any] = {"page": page, "per_page": limit, "orderby": "count", "order": "desc"}
    if query:
        params["search"] = query.strip()
    rows, totals = await _list(PRODUCTS + "/categories", params)
    return {
        "page": page,
        **totals,
        "categories": [
            {
                "id": c["id"],
                "name": _text(c["name"]),
                "parent_id": c.get("parent") or None,
                "count": c.get("count"),
                "url": _url(c["permalink"]),
            }
            for c in rows[:limit]
        ],
    }


@tool("Mosbat-e Sabz product details")
async def msz_product(
    product_id: Annotated[Id, Field(description="Product ID from msz_search, e.g. 6104980.")],
) -> dict:
    """Check stock, prices and brand, package size, container and manufacturer for one product."""
    item = await api(f"{PRODUCTS}/{product_id}")
    if not isinstance(item, dict) or item.get("id") != product_id:
        raise ApiError("No matching product returned. Choose an ID from msz_search.")
    result = _detail(item)
    if item.get("variations"):
        result["variants"] = (await _variants([item]))[product_id]
        _choose(result, item, result["variants"])
    return result


@tool("Compare Mosbat-e Sabz products")
async def msz_compare(
    product_ids: Annotated[
        list[Id],
        Field(
            min_length=2,
            max_length=5,
            description="Two to five distinct product IDs from msz_search, e.g. [6104980, 6097233].",
        ),
    ],
) -> dict:
    """Compare selected products in your order, including prices and attributes. Missing IDs are reported separately."""
    if len(set(product_ids)) != len(product_ids):
        raise ApiError("Choose distinct product IDs.")
    rows, _ = await _list(
        PRODUCTS, {"include": ",".join(map(str, product_ids)), "orderby": "include", "per_page": len(product_ids)}
    )
    by_id = {p["id"]: _detail(p) for p in rows}
    variants = await _variants(rows)
    for row in rows:
        if row["id"] in variants:
            _choose(by_id[row["id"]], row, variants[row["id"]])
    return {
        "products": [by_id[i] for i in product_ids if i in by_id],
        "missing_ids": [i for i in product_ids if i not in by_id],
    }
