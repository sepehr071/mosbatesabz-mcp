import pytest
from conftest import fixture

pytestmark = pytest.mark.anyio
BASE = "/wp-json/wc/store/v1/products"
ONE = 6104980
TWO = 6097233


@pytest.mark.parametrize("flag", ["is_in_stock", "is_purchasable", "on_sale"])
async def test_string_false_cannot_advertise_an_offer(api, client, flag):
    row = fixture("search.json")[0]
    row[flag] = "false"
    api[BASE] = [row]
    result = await client.call_tool("msz_search", {"query": "آزمون", "on_sale": flag == "on_sale"})
    assert not result.is_error and result.structured_content["products"] == []


@pytest.mark.parametrize("price", [-1, 123.45, True, "2_500"])
async def test_invalid_integer_price_is_never_quoted(api, client, price):
    row = fixture("search.json")[0]
    row["prices"]["price"] = price
    api[BASE] = [row]
    assert (await client.call_tool("msz_search", {"query": "آزمون"})).is_error


async def test_catalog_filters_and_amounts(api, client):
    api[BASE] = fixture("search.json")
    result = await client.call_tool(
        "msz_search",
        {"query": " شامپو ", "in_stock_only": True, "sort": "cheapest", "max_price": 90000000, "page": 2, "limit": 2},
    )
    assert api.params() == {
        "search": "شامپو",
        "stock_status": "instock",
        "orderby": "price",
        "order": "asc",
        "max_price": "90000000",
        "per_page": "2",
        "page": "2",
    }
    products = result.structured_content["products"]
    assert [p["id"] for p in products] == [TWO, ONE]
    assert [p["final_price"] for p in products] == [546000, 780500]
    assert products[1]["price"] == 988000
    assert products[1]["rating"] is None
    assert products[1]["url"].startswith("https://mosbatesabz.com/product/")


async def test_category_lookup_and_browse(api, client):
    api[BASE + "/categories"] = fixture("categories.json")
    cats = (await client.call_tool("msz_categories", {"query": "شامپو"})).structured_content["categories"]
    assert cats[0]["id"] == 4604
    assert api.params()["search"] == "شامپو"
    api[BASE] = fixture("search.json")
    data = await client.call_tool("msz_search", {"category_id": 4604, "on_sale": True})
    assert not data.is_error
    assert "search" not in api.params() and api.params()["category"] == "4604"
    assert api.params()["on_sale"] == "true"


async def test_details_extract_structured_attributes(api, client):
    api[f"{BASE}/{ONE}"] = fixture("product.json")
    item = (await client.call_tool("msz_product", {"product_id": ONE})).structured_content
    assert item["id"] == ONE and item["in_stock"] is True
    assert item["attributes"]["برند"] == ["کامان (Come'On)"]
    assert item["categories"][0]["id"] == 63825
    assert "description" not in item


async def test_compare_discloses_missing_ids(api, client):
    api[BASE] = [fixture("product.json")]
    data = (await client.call_tool("msz_compare", {"product_ids": [TWO, ONE]})).structured_content
    assert data["missing_ids"] == [TWO]
    assert [x["id"] for x in data["products"]] == [ONE]
    assert api.params()["include"] == f"{TWO},{ONE}"


async def test_sold_out_price_is_not_an_offer(api, client):
    data = fixture("search.json")
    data[0]["is_in_stock"] = False
    api[BASE] = data
    result = await client.call_tool("msz_search", {"query": "شامپو", "in_stock_only": False})
    assert result.structured_content["products"][0]["final_price"] is None
    data = (await client.call_tool("msz_search", {"query": "شامپو"})).structured_content
    assert len(data["products"]) == 1 and data["products"][0]["id"] == TWO


async def test_unrecognized_currency_fails_closed(api, client):
    data = fixture("search.json")
    data[0]["prices"]["currency_code"] = "USD"
    api[BASE] = data
    result = await client.call_tool("msz_search", {"query": "شامپو"})
    assert result.is_error and "currency" in result.content[0].text.lower()


async def test_malformed_and_empty_results_are_distinct(api, client):
    api[BASE] = []
    result = await client.call_tool("msz_search", {"query": "qqq"})
    assert result.structured_content["products"] == []
    api[BASE] = {"error": "service unavailable"}
    assert (await client.call_tool("msz_search", {"query": "aaa"})).is_error
    api[BASE] = "<html>Unavailable</html>"
    assert (await client.call_tool("msz_search", {"query": "bbb"})).is_error


async def test_bad_arguments_do_not_start_requests(api, client):
    for arguments in ({}, {"query": "شامپو", "min_price": 6, "max_price": 2}, {"category_id": -3}):
        assert (await client.call_tool("msz_search", arguments)).is_error
    for ids in ([ONE, ONE], [ONE], [-1, ONE], [1, 2, 3, 4, 5, 6]):
        assert (await client.call_tool("msz_compare", {"product_ids": ids})).is_error
    assert (await client.call_tool("msz_product", {"product_id": "../cart"})).is_error
    assert not api.calls


async def test_product_checks_stock_of_individual_sizes(api, client):
    api[BASE + "/1153836"] = fixture("variable.json")
    api[BASE] = fixture("variants.json")
    result = await client.call_tool("msz_product", {"product_id": 1153836})
    data = result.structured_content
    assert api.params()["include"] == "1729723,1729724" and api.params()["type"] == "variation"
    assert data["final_price"] == 439400
    assert data["variants"][0]["id"] == 1729723 and data["variants"][0]["final_price"] is None
    assert data["variants"][1]["options"]["مقدار"] == "450ml"


async def test_variable_product_range_is_not_a_guaranteed_offer(api, client):
    import httpx

    def replies(request):
        if request.url.params.get("type") == "variation":
            assert request.url.params["include"] == "1729723,1729724"
            return httpx.Response(200, json=fixture("variants.json"))
        return httpx.Response(200, json=[fixture("variable.json")])

    api[BASE] = replies
    result = await client.call_tool("msz_search", {"query": "شامپو"})
    item = result.structured_content["products"][0]
    assert item["final_price"] == 439400
    assert item["price_range"] == [4700, 439400]
    assert item["variant_id"] == 1729724
    under = await client.call_tool("msz_search", {"query": "شامپو", "max_price": 50000})
    assert under.structured_content["products"] == []
    matched = await client.call_tool("msz_search", {"query": "شامپو", "min_price": 100000})
    assert matched.structured_content["products"][0]["final_price"] == 439400


async def test_discount_inferred_from_confirmed_offer_when_sale_flag_absent(api, client):
    import httpx

    item = fixture("variable.json")
    variants = fixture("variants.json")
    api[BASE + "/1153836"] = item

    def reply(request):
        return httpx.Response(200, json=variants if request.url.params.get("type") == "variation" else [item])

    api[BASE] = reply
    product = (await client.call_tool("msz_product", {"product_id": 1153836})).structured_content
    assert product["on_sale"] is True and product["variants"][1]["on_sale"] is True
    assert product["price"] == 535800 and product["final_price"] == 439400
    assert product["variants_complete"] and not product["missing_variant_ids"]
    assert not product["variants"][0]["on_sale"]
    results = await client.call_tool("msz_search", {"query": "شامپو", "on_sale": True})
    assert results.structured_content["products"][0]["variant_id"] == 1729724
    assert results.structured_content["incomplete_product_ids"] == []


async def test_explicit_sale_flag_has_priority(api, client):
    api[BASE + "/1153836"] = fixture("variable.json")
    variants = fixture("variants.json")
    variants[0]["on_sale"] = False
    api[BASE] = variants
    product = (await client.call_tool("msz_product", {"product_id": 1153836})).structured_content
    assert product["on_sale"] is False


@pytest.mark.parametrize("wrong_parent", [True, False])
async def test_partial_variant_results_visible_even_when_filtered_out(api, client, wrong_parent):
    import httpx

    item = fixture("variable.json")
    variants = fixture("variants.json")
    if wrong_parent:
        variants[0]["parent"] = 11
    else:
        variants = variants[1:]
    api[BASE + "/1153836"] = item

    def reply(request):
        return httpx.Response(200, json=variants if request.url.params.get("type") == "variation" else [item])

    api[BASE] = reply
    product = (await client.call_tool("msz_product", {"product_id": 1153836})).structured_content
    comparison = (await client.call_tool("msz_compare", {"product_ids": [1153836, 11]})).structured_content
    for row in (product, comparison["products"][0]):
        assert row["variants_complete"] is False and row["missing_variant_ids"] == [1729724]
        assert row["final_price"] is None and row["in_stock"] is None
    results = await client.call_tool("msz_search", {"query": "شامپو"})
    assert results.structured_content["products"] == []
    assert results.structured_content["incomplete_product_ids"] == [1153836]
