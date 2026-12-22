"""Key-free planner. Deterministic, uses only the MCP tools for actions and data.

It reads the catalogue's dish vocabulary (names only) to understand requests like "paneer biryani";
everything it shows or orders comes from MCP tool results.
"""
from __future__ import annotations

import re
from functools import lru_cache

from sqlalchemy import select

from ..db import Dish, Restaurant, session_scope
from . import constraints as C

GENERIC = {"veg", "special", "combo", "regular", "large", "coastal", "masala", "style", "half", "full"}


@lru_cache(maxsize=1)
def vocabulary() -> dict:
    with session_scope() as db:
        rows = db.execute(select(Dish.name, Restaurant.cuisine).join(Restaurant)).all()
        rest = db.execute(select(Restaurant.name, Restaurant.city)).all()
    base_to_cuisine: dict[str, str] = {}
    tokens: set[str] = set()
    for name, cuisine in rows:
        base = re.sub(r"\s*\(.*?\)", "", name).strip().lower()
        base_to_cuisine.setdefault(base, cuisine)
        for t in re.findall(r"[a-z]+", base):
            if t not in GENERIC and len(t) > 2:
                tokens.add(t)
    return {"base_to_cuisine": base_to_cuisine, "tokens": tokens,
            "restaurants": [(n, c) for n, c in rest]}


def _sing(t: str) -> str:
    return t[:-1] if len(t) > 3 and t.endswith("s") and not t.endswith("ss") else t


def food_tokens(text: str) -> list[str]:
    voc = vocabulary()["tokens"]
    out = []
    for t in re.findall(r"[a-z]+", C.strip_negated(text)):
        t = _sing(t)
        if t in voc and t not in out:
            out.append(t)
    return out


def has_food_term(text: str) -> bool:
    return bool(food_tokens(text))


def dish_query(text: str) -> str | None:
    toks = food_tokens(text)
    return " ".join(toks) if toks else None


def known_dish_bases(query: str) -> list[tuple[str, str]]:
    q = query.split()
    return [(b, c) for b, c in vocabulary()["base_to_cuisine"].items() if all(t in b.split() or t in b for t in q)]


def _pretty(name: str) -> str:
    return re.sub(r"\s*\(.*?\)", "", name).strip()


async def run_rules(turn, text: str) -> None:
    p: C.Parsed = turn.parsed
    st = turn.state
    cons = st["constraints"]

    if p.wants_track or p.wants_cancel:
        await _orders(turn)
        return
    if p.wants_cart:
        out = await turn.tool("view_cart")
        if out.ok and out.data["items"]:
            await turn.say("Here's your cart; the preview is below.")
            turn.cart_mutated = True
        else:
            await turn.say("Your cart is empty. What would you like?")
        return
    if p.edit:
        await _edit(turn)
        return
    if p.wants_usual and turn.usual:
        await _usual(turn)
        return

    qty = p.quantity or 1
    max_total = cons.get("max_total")
    per_item_max = (max_total // qty) if max_total else None
    query = dish_query(text)
    if query:
        # Drop words that only restate constraints ("veg", diet words) from the dish query.
        query = " ".join(t for t in query.split() if t not in {"vegetarian", "jain"}) or None
    if p.restaurant_name:
        await _from_restaurant(turn, p.restaurant_name, qty, per_item_max)
        return

    args = {
        "query": query,
        "cuisine": p.cuisine if not query or p.cuisine == "Desserts" else None,
        "max_price": per_item_max,
        "max_eta_minutes": cons.get("max_eta"),
        "min_spice": 4 if p.spicy else None,
        "max_spice": 2 if p.mild else None,
        "sort": "price" if p.cheap else ("eta" if p.fast else "relevance"),
        "limit": 10,
    }
    out = await turn.tool("search_restaurants", args)
    if not out.ok:
        await turn.say(f"Search failed: {(out.error or {}).get('message', '')}")
        return
    if out.data["count"] == 0:
        await _nothing_found(turn, query, args, qty)
        return
    pick = _best(out.data["restaurants"], qty, max_total, query)
    if pick is None:
        await turn.say(turn.ask("I couldn't find a match within those limits. Can I relax the budget or delivery time?"))
        return
    r, d = pick
    added = await turn.tool("add_to_cart", {"dish_id": d["id"], "quantity": qty, "replace_cart": True})
    if not added.ok:
        await turn.say(f"I couldn't add {d['name']}: {(added.error or {}).get('message', '')}")
        return
    why = _why(d, r, p, cons, turn.profile)
    await turn.say(f"I picked **{_pretty(d['name'])}** from {r['name']} (rated {d['rating']}){why}.")


def _best(restaurants: list[dict], qty: int, max_total: int | None, query: str | None):
    best, best_score = None, -1e9
    for r in restaurants:
        if not r.get("accepting_orders", True):
            continue
        for d in r["matching_dishes"]:
            if not d.get("safe_for_you", True):
                continue
            if max_total and d["price"] * qty > max_total:
                continue
            score = d["rating"] + 0.4 * r["rating"] - d["eta_minutes"] / 60
            if query and all(t in d["name"].lower() for t in query.split()):
                score += 1.0
            if score > best_score:
                best, best_score = (r, d), score
    return best


def _why(d: dict, r: dict, p: C.Parsed, cons: dict, profile: dict) -> str:
    bits = []
    if p.spicy:
        bits.append(f"spice level {d['spice_level']}/5")
    if p.mild:
        bits.append("mild")
    diet = cons.get("diet") or profile["diet"]
    if diet in ("veg", "jain", "eggetarian"):
        bits.append({"veg": "vegetarian", "jain": "Jain-friendly", "eggetarian": "eggetarian-friendly"}[diet])
    avoid = sorted(set(cons.get("allergens", [])) | set(profile["allergens"]))
    if avoid:
        bits.append("no " + ", ".join(a.replace("_", " ") for a in avoid))
    bits.append(f"₹{d['price']}")
    bits.append(f"about {d['eta_minutes']} min away")
    return ": " + ", ".join(bits)


async def _nothing_found(turn, query: str | None, args: dict, qty: int) -> None:
    """Explain why nothing matched and offer safe alternatives.

    Three cases: the dish exists nearby but is unsafe for this user (refuse, say why); it exists and is safe
    but the user's limits (budget, time, spice) rule it out; or nobody nearby serves it."""
    cons = turn.state["constraints"]
    p: C.Parsed = turn.parsed
    label = (query.title() if query else (p.cuisine or "that"))
    probe = await turn.tool("search_restaurants", {"query": query, "cuisine": args.get("cuisine"),
                                                   "include_blocked": True, "limit": 10})
    safe, blocked = [], []
    if probe.ok:
        for r in probe.data["restaurants"]:
            for d in r["matching_dishes"]:
                (safe if d.get("safe_for_you", True) else blocked).append((r, d))

    if safe:
        # Exists and is safe: the stated limits are the problem.
        limits = []
        if args.get("max_price"):
            limits.append(f"under ₹{args['max_price'] * qty if qty > 1 else args['max_price']}")
        if args.get("max_eta_minutes"):
            limits.append(f"within {args['max_eta_minutes']} min")
        if args.get("min_spice"):
            limits.append("spicy")
        if args.get("max_spice"):
            limits.append("mild")
        safe.sort(key=lambda x: (x[1]["price"], x[1]["eta_minutes"]))
        msg = (f"Nothing{' for ' + label if query or p.cuisine else ''} fits {' and '.join(limits) or 'those limits'} "
               "and your profile.")
        await _offer(turn, msg, safe[:3], qty, "closest options")
        return

    if blocked:
        reasons = sorted({r.split(": ", 1)[-1] for _, d in blocked for r in d.get("blocked_reasons", [])})
        msg = (f"I can't order {label} for you: every option near you "
               f"{_join(reasons)}, so I haven't added anything.")
    else:
        msg = f"No restaurant near you in {turn.profile['address']['city']} serves {label} right now."
    offers = await _alternatives(turn, query, args, qty)
    await _offer(turn, msg, offers, qty, "safe options instead")


def _join(reasons: list[str]) -> str:
    rs = [r.replace("contains", "contains").replace("dish is", "is") for r in reasons]
    if len(rs) <= 1:
        return rs[0] if rs else "doesn't fit your profile"
    return ", or ".join([", ".join(rs[:-1]), rs[-1]])


async def _alternatives(turn, query: str | None, args: dict, qty: int) -> list:
    """Safe alternatives: same cuisine, then the main ingredient, then the best-rated safe dishes nearby."""
    seen, offers = set(), []
    base_cuisine = None
    if query:
        bases = known_dish_bases(query)
        if bases:
            base_cuisine = bases[0][1]
    tries = []
    if base_cuisine:
        tries.append({"cuisine": base_cuisine})
    elif args.get("cuisine"):
        tries.append({"cuisine": args["cuisine"]})
    allergens = set(turn.constraints.get("allergens", [])) | set(turn.profile["allergens"])
    for t in (query or "").split():
        if t not in {"biryani", "curry", "rice", "fried", "masala"} and t not in allergens and t != "egg":
            tries.append({"query": t})
            break
    tries.append({})
    for extra in tries:
        a = {"max_price": args.get("max_price"), "max_eta_minutes": args.get("max_eta_minutes"), "limit": 6,
             **extra}
        out = await turn.tool("search_restaurants", a)
        if not out.ok:
            continue
        for r in out.data["restaurants"]:
            for d in r["matching_dishes"][:2]:
                name = _pretty(d["name"]).lower()
                if query and all(tok in name for tok in query.split()):
                    continue
                if name in seen:
                    continue
                seen.add(name)
                offers.append((r, d))
        if len(offers) >= 3:
            break
    return offers[:3]


async def _offer(turn, msg: str, offers: list, qty: int, label: str) -> None:
    if offers:
        turn.state["offers"] = [{"dish_id": d["id"], "quantity": qty} for _, d in offers]
        turn.state["awaiting"] = "choose_offer"
        q = f"{qty} × " if qty > 1 else ""
        lines = [f"{i + 1}. {q}{_pretty(d['name'])} from {r['name']}: ₹{d['price']}"
                 f"{' each' if qty > 1 else ''}, about {d['eta_minutes']} min"
                 for i, (r, d) in enumerate(offers)]
        msg += f" Here are {label}:\n" + "\n".join(lines) + "\nWant one of these? Reply 1, 2 or 3."
    else:
        msg += " I couldn't find a safe alternative nearby either. Want to try something else?"
    turn.asked_question = True
    await turn.say(msg)


async def _from_restaurant(turn, name: str, qty: int, per_item_max: int | None) -> None:
    out = await turn.tool("search_restaurants", {"query": name, "max_price": per_item_max, "include_closed": True,
                                                 "include_blocked": True, "limit": 5})
    name_toks = [t for t in re.findall(r"[a-z0-9]+", name.lower())]
    exact = []
    if out.ok:
        for r in out.data["restaurants"]:
            rt = re.findall(r"[a-z0-9]+", r["name"].lower())
            if all(t in rt for t in name_toks):
                exact.append(r)
    if exact and not exact[0]["accepting_orders"]:
        r = exact[0]
        offers = await _alternatives(turn, None, {"cuisine": r["cuisine"], "max_price": per_item_max}, qty)
        await _offer(turn, f"{r['name']} is {r.get('closed_reason') or 'closed'} and can't take orders right now.",
                     offers, qty, f"open {r['cuisine']} options nearby")
        return
    if exact:
        exact[0]["matching_dishes"] = [d for d in exact[0]["matching_dishes"] if d.get("safe_for_you", True)]
    if not exact:
        city = turn.profile["address"]["city"]
        words = [t for t in name_toks if not t.isdigit()]
        nums = [t for t in name_toks if t.isdigit()]
        in_city = [n for n, c in vocabulary()["restaurants"] if c == city]
        cands = [n for n in in_city if any(x in n.lower().split() for x in nums)]
        cands += [n for n in in_city if n not in cands and any(w in n.lower().split() for w in words)]
        cands = cands[:3]
        if cands:
            turn.state["restaurant_options"] = cands
            turn.state["awaiting"] = "choose_restaurant"
            turn.state["pending_qty"] = qty
        hint = f" Did you mean {', '.join(cands[:-1]) + ' or ' + cands[-1] if len(cands) > 1 else cands[0]}?" \
            if cands else " Could you check the name, or tell me a cuisine instead?"
        await turn.say(turn.ask(f"I couldn't find a restaurant called \"{name.title()}\" delivering to you in "
                                f"{city}.{hint}"))
        return
    r = exact[0]
    if not r["matching_dishes"]:
        await turn.say(turn.ask(f"{r['name']} has nothing that fits your diet and allergies right now. "
                                "Want me to suggest another place?"))
        return
    d = max(r["matching_dishes"], key=lambda x: (x["rating"], -x["eta_minutes"]))
    added = await turn.tool("add_to_cart", {"dish_id": d["id"], "quantity": qty, "replace_cart": True})
    if added.ok:
        await turn.say(f"From {r['name']}, the top-rated dish that fits your profile is **{_pretty(d['name'])}** "
                       f"(rated {d['rating']}, ₹{d['price']}).")
    else:
        await turn.say(f"I couldn't add it: {(added.error or {}).get('message', '')}")


async def _edit(turn) -> None:
    p: C.Parsed = turn.parsed
    st = turn.state
    if turn.cart_cache is not None:
        from types import SimpleNamespace
        cart = SimpleNamespace(ok=True, data=turn.cart_cache)
    else:
        cart = await turn.tool("view_cart")
    items = cart.data["items"] if cart.ok else []
    if not items:
        await turn.say(turn.ask("Your cart is empty. What would you like to order?"))
        return

    def find(target: str | None) -> dict | None:
        if target:
            toks = [t for t in re.findall(r"[a-z]+", target.lower()) if t not in {"one", "it", "that", "dish"}]
            for it in items:
                if toks and all(t in it["name"].lower() for t in toks):
                    return it
        for it in items:
            if it["dish_id"] == st.get("last_item"):
                return it
        return items[-1]

    if p.edit == "set_qty":
        it = find(None)
        out = await turn.tool("add_to_cart", {"dish_id": it["dish_id"], "quantity": p.edit_qty, "mode": "set"})
        if out.ok:
            await turn.say(f"Updated: {p.edit_qty} × {_pretty(it['name'])}.")
        return
    if p.edit == "add_more":
        it = find(None)
        out = await turn.tool("add_to_cart", {"dish_id": it["dish_id"], "quantity": 1})
        if out.ok:
            await turn.say(f"Added one more {_pretty(it['name'])}.")
        return
    if p.edit == "remove":
        it = find(p.edit_target)
        out = await turn.tool("add_to_cart", {"dish_id": it["dish_id"], "mode": "remove"})
        if out.ok:
            await turn.say(f"Removed {_pretty(it['name'])}.")
        return
    # swap / alternative
    it = find(p.edit_target)
    rid = cart.data["restaurant"]["id"]
    menu = await turn.tool("get_menu", {"restaurant_id": rid, "only_safe": True})
    if not menu.ok:
        await turn.say("I couldn't load the menu to find a swap.")
        return
    in_cart = {i["dish_id"] for i in items}
    cur_base = _pretty(it["name"]).lower()
    want_mild = p.mild or "less spicy" in p.text.lower() or "milder" in p.text.lower()
    want_cheap = p.cheap
    want_spicy = p.spicy
    cands = []
    for d in menu.data["dishes"]:
        if d["id"] in in_cart or _pretty(d["name"]).lower() == cur_base:
            continue
        if want_mild and d["spice_level"] >= it["spice_level"]:
            continue
        if want_spicy and d["spice_level"] <= it["spice_level"]:
            continue
        if want_cheap and d["price"] >= it["unit_price"]:
            continue
        cands.append(d)
    if not cands:
        await turn.say(turn.ask(f"{cart.data['restaurant']['name']} has no safe option that fits that change. "
                                "Want me to look at other restaurants?"))
        return
    cands.sort(key=lambda d: (abs(d["price"] - it["unit_price"]) / 100 - d["rating"]))
    new = cands[0]
    await turn.tool("add_to_cart", {"dish_id": it["dish_id"], "mode": "remove"})
    out = await turn.tool("add_to_cart", {"dish_id": new["id"], "quantity": it["quantity"]})
    if out.ok:
        detail = f"spice {new['spice_level']}/5 instead of {it['spice_level']}/5" if want_mild or want_spicy \
            else f"₹{new['price']}"
        await turn.say(f"Swapped {_pretty(it['name'])} for **{_pretty(new['name'])}** ({detail}).")


async def _usual(turn) -> None:
    u = turn.usual
    first = True
    for d in u["top_dishes"][:2]:
        out = await turn.tool("add_to_cart", {"dish_id": d["dish_id"], "quantity": 1, "replace_cart": first})
        first = False
        if not out.ok:
            await turn.say(f"I couldn't add {d['name']}: {(out.error or {}).get('message', '')}")
            return
    await turn.say(f"Your usual from **{u['restaurant_name']}** is in the cart.")


async def _orders(turn) -> None:
    p = turn.parsed
    oid = turn.state.get("last_order_id")
    m = re.search(r"\bTW[0-9A-F]{8}\b", p.text.upper())
    if m:
        oid = m.group(0)
    if p.wants_cancel:
        if not oid:
            t = await turn.tool("track_order", {})
            oid = t.data["order_id"] if t.ok else None
        if not oid:
            await turn.say("I can't find an order to cancel.")
            return
        out = await turn.tool("cancel_order", {"order_id": oid, "reason": "Cancelled from Genie chat"})
        if out.ok:
            await turn.say(f"Order {oid} is cancelled.")
        else:
            await turn.say(f"I couldn't cancel it: {(out.error or {}).get('message', '')}")
        return
    out = await turn.tool("track_order", {"order_id": oid} if oid else {})
    if not out.ok:
        await turn.say("You don't have any orders yet.")
        return
    o = out.data
    label = o["status"].replace("_", " ").lower()
    eta = f", about {o['minutes_remaining']} min to go" if o["status"] not in ("DELIVERED", "CANCELLED") else ""
    await turn.say(f"Order {o['order_id']} from {o['restaurant']['name']} is **{label}**{eta}.")
