import pytest

pytestmark = [pytest.mark.anyio, pytest.mark.live]


async def call(client, name, **args):
    result = await client.call_tool(name, args)
    assert not result.is_error, result.content[0].text
    return result.structured_content


async def test_live_search_details_and_comparison(client):
    results = await call(client, "msz_search", query="شامپو", limit=4)
    products = results["products"]
    assert 2 <= len(products) <= 4
    ids = [p["id"] for p in products[:2]]
    detail = await call(client, "msz_product", product_id=ids[0])
    assert detail["id"] == ids[0] and detail["title"] and detail["url"].startswith("https://mosbatesabz.com/")
    comparison = await call(client, "msz_compare", product_ids=ids[::-1])
    assert not comparison["missing_ids"]
    assert [p["id"] for p in comparison["products"]] == ids[::-1]


async def test_live_categories_and_filters(client):
    cats = await call(client, "msz_categories", query="شامپو", limit=4)
    assert cats["categories"]
    category = cats["categories"][0]["id"]
    result = await call(client, "msz_search", category_id=category, sort="popular", limit=4)
    assert result["products"]
    offers = await call(client, "msz_search", query="شامپو", max_price=800000, sort="cheapest", limit=8)
    prices = [p["final_price"] for p in offers["products"]]
    assert prices and all(0 < x <= 800000 for x in prices)


async def test_live_package_prices(client):
    item = await call(client, "msz_product", product_id=1153836)
    assert len(item["variants"]) >= 2
    assert item["variants_complete"] and not item["missing_variant_ids"]
    if item["final_price"] and item["price"] and item["final_price"] < item["price"]:
        assert item["on_sale"] is True
    amounts = [v["final_price"] for v in item["variants"] if v["in_stock"] and v["final_price"]]
    assert item["final_price"] == min(amounts, default=None)
    assert all(v["final_price"] is None for v in item["variants"] if not v["in_stock"])
