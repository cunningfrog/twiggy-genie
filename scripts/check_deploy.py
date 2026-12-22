"""Check a deployment the way a reviewer (or an incognito window) would: no cookies, no saved login.

Usage: python scripts/check_deploy.py https://your-app.onrender.com

It checks the web app and health endpoint, a demo login, the required POST /api/eval/token contract,
the MCP endpoint's auth and exact tool names over Streamable HTTP, get_menu R001, add_to_cart D0001,
and that place_order refuses a made-up confirmation id. It places no order.
"""
from __future__ import annotations

import asyncio
import os
import sys

import httpx

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

REQUIRED_TOOLS = {"search_restaurants", "get_menu", "add_to_cart", "view_cart", "preview_order", "place_order",
                  "track_order", "cancel_order"}
results: list[tuple[bool, str]] = []


def check(ok: bool, label: str) -> bool:
    results.append((ok, label))
    print(("PASS " if ok else "FAIL ") + label, flush=True)
    return ok


async def mcp_checks(base: str, token: str) -> None:
    from app.agent.mcp_client import TwiggyMCP

    async with TwiggyMCP(token, url=base + "/mcp") as m:
        names = {t.name for t in await m.list_tools()}
        check(names == REQUIRED_TOOLS, f"MCP tools are exactly the 8 required names ({sorted(names)})")
        menu = await m.call("get_menu", {"restaurant_id": "R001"})
        check(menu.ok and len(menu.data["dishes"]) == 25, "get_menu R001 returns 25 dishes")
        add = await m.call("add_to_cart", {"dish_id": "D0001"})
        check(add.ok, "add_to_cart D0001 works for a non-veg test user")
        fake = await m.call("place_order", {"confirmation_id": "cnf_made_up"})
        check(not fake.ok and fake.error.get("error_code") == "INVALID_CONFIRMATION",
              "place_order refuses a made-up confirmation id")
        await m.call("add_to_cart", {"dish_id": "D0001", "mode": "remove"})


def main() -> None:
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    base = sys.argv[1].rstrip("/")
    http = httpx.Client(timeout=60, follow_redirects=True)  # a fresh client: no cookies, like incognito

    r = http.get(base + "/")
    check(r.status_code == 200 and "Twiggy" in r.text, f"web app loads at {base}/")
    r = http.get(base + "/healthz")
    check(r.status_code == 200, "/healthz is up")
    r = http.post(base + "/api/auth/login", json={"email": "demo.veg@twiggy.app",
                                                  "password": os.getenv("DEMO_PASSWORD", "twiggy-demo-2026")})
    check(r.status_code == 200 and "token" in r.json(), "README demo login works (demo.veg@twiggy.app)")
    r = http.post(base + "/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    check(r.status_code == 401, "/mcp rejects requests without a bearer token (401)")
    r = http.post(base + "/api/eval/token", json={"diet": "nonveg", "allergens": [], "city": "Bengaluru",
                                                  "budget": 500})
    ok = check(r.status_code == 200 and bool(r.json().get("token")), "POST /api/eval/token returns {\"token\"}")
    if ok:
        try:
            asyncio.run(mcp_checks(base, r.json()["token"]))
        except Exception as e:  # noqa: BLE001
            check(False, f"MCP over Streamable HTTP ({type(e).__name__}: {e})")
    failed = [label for ok, label in results if not ok]
    print(f"\n{len(results) - len(failed)}/{len(results)} checks passed")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
