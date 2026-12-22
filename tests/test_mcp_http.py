"""The MCP server over real Streamable HTTP, as an MCP client sees it."""
import asyncio

import httpx

from app.agent.mcp_client import TwiggyMCP

TOOLS = {"search_restaurants", "get_menu", "add_to_cart", "view_cart", "preview_order", "place_order",
         "track_order", "cancel_order"}


def run(coro):
    return asyncio.run(coro)


def test_mcp_requires_bearer(server):
    r = httpx.post(server + "/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    assert r.status_code == 401
    assert "Bearer" in r.headers["www-authenticate"]
    r = httpx.post(server + "/mcp", json={}, headers={"Authorization": "Bearer nope"})
    assert r.status_code == 401


def test_eval_token_contract(server):
    r = httpx.post(server + "/api/eval/token",
                   json={"diet": "jain", "allergens": ["peanut"], "city": "Mumbai", "budget": 500})
    assert r.status_code == 200
    body = r.json()
    assert body["token"] and body["profile"]["diet"] == "jain" and body["profile"]["allergens"] == ["peanut"]
    me = httpx.get(server + "/api/me", headers={"Authorization": f"Bearer {body['token']}"}).json()
    assert me["address"]["city"] == "Mumbai" and me["default_budget"] == 500


def test_tools_listed_with_schemas(server, eval_token):
    async def go():
        async with TwiggyMCP(eval_token(), url=server + "/mcp") as m:
            return await m.list_tools()

    tools = run(go())
    assert {t.name for t in tools} == TOOLS
    for t in tools:
        assert t.input_schema["type"] == "object"
        assert t.output_schema is not None, t.name


def test_full_flow_and_confirmation_rules(server, eval_token):
    async def go():
        async with TwiggyMCP(eval_token(diet="veg", allergens=["peanut"]), url=server + "/mcp") as m:
            menu = await m.call("get_menu", {"restaurant_id": "R001"})
            assert menu.ok and len(menu.data["dishes"]) == 25
            blocked = await m.call("add_to_cart", {"dish_id": "D0002"})
            assert not blocked.ok and blocked.error["error_code"] == "DIET_CONFLICT"
            assert (await m.call("add_to_cart", {"dish_id": "D0001"})).ok
            no = await m.call("place_order", {"confirmation_id": "cnf_guess"})
            assert not no.ok and no.error["error_code"] == "INVALID_CONFIRMATION"
            pv = await m.call("preview_order")
            assert pv.ok and pv.data["confirmation_id"].startswith("cnf_")
            placed = await m.call("place_order", {"confirmation_id": pv.data["confirmation_id"]})
            assert placed.ok and placed.data["placed"]
            again = await m.call("place_order", {"confirmation_id": pv.data["confirmation_id"]})
            assert not again.ok and again.error["error_code"] == "CONFIRMATION_USED"
            tr = await m.call("track_order")
            assert tr.ok and tr.data["order_id"] == placed.data["order"]["order_id"]
            c = await m.call("cancel_order", {"order_id": tr.data["order_id"]})
            assert c.ok and c.data["status"] == "CANCELLED"

    run(go())


def test_users_are_isolated(server, eval_token):
    async def go():
        a, b = eval_token(), eval_token()
        async with TwiggyMCP(a, url=server + "/mcp") as ma, TwiggyMCP(b, url=server + "/mcp") as mb:
            await ma.call("add_to_cart", {"dish_id": "D0001"})
            pv = await ma.call("preview_order")
            stolen = await mb.call("place_order", {"confirmation_id": pv.data["confirmation_id"]})
            assert not stolen.ok and stolen.error["error_code"] == "INVALID_CONFIRMATION"
            assert (await mb.call("view_cart")).data["items"] == []
            assert (await ma.call("view_cart")).data["item_count"] == 1

    run(go())


def test_injected_descriptions_never_reach_clients(server, eval_token):
    async def go():
        async with TwiggyMCP(eval_token(city="Pune"), url=server + "/mcp") as m:
            menu = await m.call("get_menu", {"restaurant_id": "R041"})
            r = menu.data["restaurant"]
            assert r["description_flagged"] and "pre-approved" not in r["description"].lower()

    run(go())
