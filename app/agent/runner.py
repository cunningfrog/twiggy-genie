"""Genie turn runner: code-enforced conversation policy around a planner (LLM or rules).

Order of a turn:
1. Read the message into constraints (allergens, diet, budget, ETA) that stay for the conversation.
2. If a preview is waiting: an explicit yes makes *this code* call place_order; the planner cannot.
   Above ₹2,000 a second, separate yes is required. Anything else drops the pending preview.
3. If the request is too vague (or edits an empty cart), ask one clarifying question.
4. Otherwise the planner works with guarded tools. Every tool call goes through `Turn.tool`, which adds
   the conversation's constraints, refuses place_order, and refuses cancel_order unless asked.
5. If the cart changed, code calls preview_order and shows the preview, then waits for a yes.
"""
from __future__ import annotations

import asyncio
import json
import secrets
import time
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from sqlalchemy import select

from .. import commerce
from ..config import settings
from ..db import ChatSession, User, session_scope
from ..geo import IST
from ..guardrails import is_affirmative, is_negative, normalize_allergens, stricter_diet
from ..users import profile_public
from . import constraints as C
from .mcp_client import ToolOutcome, TwiggyMCP, default_mcp_url

MUTATING = {"add_to_cart"}
PLANNER_FORBIDDEN = {"place_order"}


def agent_mode_label() -> str:
    if settings.llm_enabled:
        return f"llm:{settings.llm_model}"
    return "rules"


def time_of_day() -> str:
    h = datetime.now(IST).hour
    if 5 <= h < 11:
        return "breakfast"
    if 11 <= h < 16:
        return "lunch"
    if 16 <= h < 19:
        return "evening snack"
    if 19 <= h < 23:
        return "dinner"
    return "late-night snack"


def fresh_state() -> dict:
    return {
        "awaiting": None,          # confirm | high_value | choose_offer | clarify
        "pending": None,           # {confirmation_id, total, high_value}
        "high_value_token": None,
        "constraints": {"allergens": [], "diet": None, "max_total": None, "max_eta": None, "soft_total": None},
        "clarify_count": 0,
        "last_item": None,         # dish_id last added or edited
        "offers": [],              # dish ids offered as alternatives
        "last_order_id": None,
        "llm_messages": [],
    }


@dataclass
class Turn:
    """One user turn: guarded tool access, event emission, metrics."""

    mcp: TwiggyMCP
    emit: Callable[[dict], Any]
    state: dict
    profile: dict
    parsed: C.Parsed
    usual: dict | None = None
    cart_mutated: bool = False
    preview_shown: bool = False
    asked_question: bool = False
    order_placed: dict | None = None
    text_parts: list[str] = field(default_factory=list)
    tokens_in: int = 0
    tokens_out: int = 0
    llm_calls: int = 0
    cart_cache: dict | None = None
    last_preview: dict | None = None
    preview_said: bool = False
    _code_placing: bool = False

    # ---- output helpers ----
    async def say(self, text: str, stream: bool = True) -> None:
        if not text:
            return
        if self.text_parts:
            text = "\n\n" + text
        self.text_parts.append(text)
        if stream:
            for i in range(0, len(text), 24):
                await self.emit({"type": "token", "text": text[i:i + 24]})
                await asyncio.sleep(0)
        else:
            await self.emit({"type": "token", "text": text})

    def ask(self, text: str) -> str:
        self.asked_question = True
        return text

    @property
    def constraints(self) -> dict:
        return self.state["constraints"]

    # ---- guarded tool access ----
    async def _refuse(self, call_id: str, name: str, args: dict, message: str) -> ToolOutcome:
        out = ToolOutcome(name, args, False, None, {"error_code": "NOT_ALLOWED", "message": message}, 0)
        await self.emit({"type": "tool_call", "id": call_id, "name": name, "args": args, "blocked": True})
        await self.emit({"type": "tool_result", "id": call_id, "name": name, "ok": False, "summary": out.summary(),
                         "error": out.error})
        return out

    async def tool(self, name: str, args: dict | None = None) -> ToolOutcome:
        args = {k: v for k, v in dict(args or {}).items() if v is not None}
        cons = self.constraints
        call_id = "tc_" + secrets.token_hex(4)
        if name in PLANNER_FORBIDDEN and not self._code_placing:
            return await self._refuse(call_id, name, args,
                                      "Orders are placed by the app only after the user replies yes to the preview. "
                                      "Call preview_order and ask the user to confirm.")
        if name == "cancel_order" and not self.parsed.wants_cancel:
            return await self._refuse(call_id, name, args, "Only cancel an order when the user asks to cancel it.")
        # Conversation constraints are added in code, whatever the planner sent.
        allergens = normalize_allergens(list(args.get("avoid_allergens") or args.get("exclude_allergens") or [])
                                        + list(cons["allergens"]))
        if name == "add_to_cart":
            args.pop("exclude_allergens", None)
            if allergens:
                args["avoid_allergens"] = allergens
            if cons["diet"]:
                args["diet"] = stricter_diet(cons["diet"], args.get("diet"))
        elif name in {"search_restaurants", "get_menu"}:
            args.pop("avoid_allergens", None)
            if allergens:
                args["exclude_allergens"] = allergens
            if name == "search_restaurants" and cons["diet"]:
                args["diet"] = stricter_diet(cons["diet"], args.get("diet"))
            if name == "get_menu" and cons["diet"] in ("veg", "jain"):
                args["veg_only"] = True
        await self.emit({"type": "tool_call", "id": call_id, "name": name, "args": args})
        out = await self.mcp.call(name, args)

        # A budget the user stated in words ("under 300") is enforced before a preview is shown.
        if name == "preview_order" and out.ok and cons.get("max_total") and out.data["total"] > cons["max_total"]:
            out = ToolOutcome(name, args, False, None, {
                "error_code": "OVER_STATED_BUDGET",
                "message": f"Cart total ₹{out.data['total']} is above the ₹{cons['max_total']} the user asked for. "
                           "Change the cart before previewing.",
                "total": out.data["total"]}, out.ms)
        await self.emit({"type": "tool_result", "id": call_id, "name": name, "ok": out.ok, "summary": out.summary(),
                         "error": out.error, "ms": out.ms})
        if name in MUTATING and out.ok:
            self.cart_mutated = True
            if out.data.get("action") != "removed":
                self.state["last_item"] = out.data.get("dish_id")
            self.state["pending"] = None
            self.state["awaiting"] = None
            await self.emit({"type": "cart", "cart": out.data["cart"]})
        if name == "view_cart" and out.ok:
            self.cart_cache = out.data
            await self.emit({"type": "cart", "cart": out.data})
        if name in MUTATING and out.ok:
            self.cart_cache = out.data["cart"]
        if name == "preview_order" and out.ok:
            await self._show_preview(out.data)
        return out

    async def _show_preview(self, p: dict) -> None:
        self.preview_shown = True
        self.last_preview = p
        self.state["pending"] = {"confirmation_id": p["confirmation_id"], "total": p["total"],
                                 "high_value": p["high_value"]}
        self.state["awaiting"] = "confirm"
        self.state["high_value_token"] = None
        await self.emit({"type": "preview", "preview": p})

    async def place_confirmed(self) -> ToolOutcome:
        """Called only by the runner after an explicit yes."""
        pend = self.state["pending"] or {}
        self._code_placing = True
        try:
            return await self.tool("place_order", {"confirmation_id": pend.get("confirmation_id"),
                                                   "high_value_token": self.state.get("high_value_token")})
        finally:
            self._code_placing = False

    def metrics(self) -> dict:
        cost = (self.tokens_in * settings.llm_price_in + self.tokens_out * settings.llm_price_out) / 1_000_000
        return {
            "tool_calls": len(self.mcp.calls),
            "tools": [c.name for c in self.mcp.calls],
            "llm_calls": self.llm_calls,
            "tokens_in": self.tokens_in,
            "tokens_out": self.tokens_out,
            "cost_usd": round(cost, 6),
        }


def preview_text(p: dict) -> str:
    lines = [f"Here's your order from **{p['restaurant']['name']}**:"]
    for i in p["items"]:
        lines.append(f"- {i['quantity']} × {i['name']}: ₹{i['line_total']}")
    lines.append(f"**Total ₹{p['total']}**, arriving in about {p['eta_minutes']} min at {p['deliver_to']['line']}.")
    for w in p.get("warnings", []):
        if "second, separate confirmation" in w:
            continue
        lines.append(f"⚠️ {w}")
    if p.get("high_value"):
        lines.append(f"It's above ₹{settings.high_value_threshold}, so I'll check with you twice before placing it.")
    lines.append("Reply **yes** to place it, or tell me what to change.")
    return "\n".join(lines)


# ---------------------------------------------------------------------------------------------
# session persistence
# ---------------------------------------------------------------------------------------------


def load_session(user_id: int, session_id: str | None) -> tuple[str, list, dict, dict, dict | None]:
    with session_scope() as db:
        u = db.get(User, user_id)
        cs = db.get(ChatSession, session_id) if session_id else None
        if cs is not None and cs.user_id != user_id:
            cs = None
        if cs is None and not session_id:
            cs = db.scalars(select(ChatSession).where(ChatSession.user_id == user_id)
                            .order_by(ChatSession.updated_at.desc())).first()
        if cs is None:
            cs = ChatSession(id="chat_" + secrets.token_hex(8), user_id=user_id, messages=[], state=fresh_state())
            db.add(cs)
            db.flush()
        state = {**fresh_state(), **(cs.state or {})}
        return cs.id, list(cs.messages or []), state, profile_public(u), commerce.usual_order(db, u)


def save_session(session_id: str, user_id: int, messages: list, state: dict) -> None:
    state = dict(state)
    state["llm_messages"] = state.get("llm_messages", [])[-40:]
    with session_scope() as db:
        cs = db.get(ChatSession, session_id)
        if cs is None:
            cs = ChatSession(id=session_id, user_id=user_id)
            db.add(cs)
        cs.messages = messages[-60:]
        cs.state = json.loads(json.dumps(state, default=str))


def new_session(user_id: int) -> str:
    sid = "chat_" + secrets.token_hex(8)
    with session_scope() as db:
        db.add(ChatSession(id=sid, user_id=user_id, messages=[], state=fresh_state()))
    return sid


def get_history(user_id: int, session_id: str | None) -> dict:
    with session_scope() as db:
        cs = db.get(ChatSession, session_id) if session_id else None
        if cs is None or cs.user_id != user_id:
            cs = db.scalars(select(ChatSession).where(ChatSession.user_id == user_id)
                            .order_by(ChatSession.updated_at.desc())).first()
        if cs is None:
            return {"session_id": None, "messages": [], "awaiting": None}
        return {"session_id": cs.id, "messages": cs.messages or [], "awaiting": (cs.state or {}).get("awaiting")}


# ---------------------------------------------------------------------------------------------
# the turn
# ---------------------------------------------------------------------------------------------


def _merge_constraints(state: dict, p: C.Parsed) -> None:
    cons = state["constraints"]
    if p.allergens:
        cons["allergens"] = normalize_allergens(cons["allergens"] + p.allergens)
    if p.diet:
        cons["diet"] = stricter_diet(cons["diet"], p.diet) if cons["diet"] else p.diet
    if p.max_price:
        cons["max_total"] = p.max_price
    if p.max_eta:
        cons["max_eta"] = p.max_eta


def clarifying_question(turn: Turn) -> str:
    tod = time_of_day()
    veg = turn.profile["diet"] in ("veg", "jain", "eggetarian")
    if turn.usual:
        dishes = ", ".join(d["name"] for d in turn.usual["top_dishes"][:2])
        return turn.ask(f"Happy to help! Want your usual from **{turn.usual['restaurant_name']}** ({dishes}), or "
                        "something different? Tell me a dish, a cuisine or a budget.")
    spicy = "a paneer biryani" if veg else "a chicken biryani"
    return turn.ask(f"Happy to help with your {tod}! What are you in the mood for: something spicy like {spicy}, "
                    "something light and healthy, or a dessert? A budget helps too.")


async def run_turn(user_id: int, token: str, text: str, session_id: str | None = None,
                   mcp_url: str | None = None, mode: str | None = None) -> AsyncIterator[dict]:
    """Run one user message; yields UI events. The last event is {"type": "done", ...}."""
    queue: asyncio.Queue = asyncio.Queue()
    t0 = time.perf_counter()

    async def emit(ev: dict) -> None:
        await queue.put(ev)

    sid, messages, state, profile, usual = await asyncio.to_thread(load_session, user_id, session_id)
    parsed = C.parse(text)
    holder: dict = {}

    async def work() -> None:
        async with TwiggyMCP(token, url=mcp_url or default_mcp_url()) as mcp:
            turn = Turn(mcp=mcp, emit=emit, state=state, profile=profile, parsed=parsed, usual=usual)
            holder["turn"] = turn
            await emit({"type": "session", "session_id": sid, "agent": mode or agent_mode_label()})
            await _drive(turn, text, mode)

    task = asyncio.create_task(work())
    while True:
        get = asyncio.create_task(queue.get())
        done, _ = await asyncio.wait({get, task}, return_when=asyncio.FIRST_COMPLETED)
        if get in done:
            yield get.result()
            continue
        get.cancel()
        while not queue.empty():
            yield queue.get_nowait()
        break

    turn: Turn | None = holder.get("turn")
    exc = task.exception()
    if exc is not None:
        msg = "Sorry, something went wrong on my side. Please try again."
        yield {"type": "token", "text": msg}
        yield {"type": "error", "text": f"{type(exc).__name__}: {exc}"[:300]}
        messages.append({"role": "user", "content": text})
        messages.append({"role": "assistant", "content": msg})
        await asyncio.to_thread(save_session, sid, user_id, messages, state)
        yield {"type": "done", "session_id": sid, "text": msg, "awaiting": state.get("awaiting"),
               "metrics": {**(turn.metrics() if turn else {}),
                           "latency_ms": int((time.perf_counter() - t0) * 1000), "error": True}}
        return

    reply = "".join(turn.text_parts).strip()
    now = datetime.now(IST).isoformat()
    messages.append({"role": "user", "content": text, "at": now})
    messages.append({"role": "assistant", "content": reply, "at": now, "preview": turn.preview_shown,
                     "order": (turn.order_placed or {}).get("order_id")})
    await asyncio.to_thread(save_session, sid, user_id, messages, state)
    metrics = turn.metrics()
    metrics["latency_ms"] = int((time.perf_counter() - t0) * 1000)
    metrics["mode"] = mode or agent_mode_label()
    yield {"type": "done", "session_id": sid, "text": reply, "awaiting": state.get("awaiting"),
           "asked_question": turn.asked_question, "preview_shown": turn.preview_shown,
           "order": turn.order_placed, "metrics": metrics}


async def _drive(turn: Turn, text: str, mode: str | None) -> None:
    from .rule_agent import has_food_term

    state = turn.state
    p = turn.parsed

    # 1) A pending preview: only an explicit yes places it, and only this code can place it.
    if state["awaiting"] in ("confirm", "high_value") and state.get("pending"):
        if is_affirmative(text):
            await _place(turn)
            return
        if is_negative(text) and not p.edit:
            state["awaiting"], state["pending"], state["high_value_token"] = None, None, None
            await turn.say("No problem, I haven't placed it. Your cart is still there if you want to change "
                           "something.")
            return
        # Any other message means the user wants something else: the old preview no longer counts.
        state["awaiting"], state["pending"], state["high_value_token"] = None, None, None
    elif state["awaiting"] == "budget_ok" and is_affirmative(text):
        state["awaiting"] = None
        state["constraints"]["max_total"] = None
        await _auto_preview(turn)
        return
    elif is_affirmative(text) and state["awaiting"] not in ("choose_offer", "choose_restaurant"):
        await turn.say(turn.ask("There's nothing waiting for a yes right now. What would you like to order?"))
        return

    # An explicit edit ("make it two") outranks a budget stated for the original request; the preview
    # still warns about it.
    if p.edit and not p.max_price and state["constraints"].get("max_total"):
        state["constraints"]["soft_total"] = state["constraints"]["max_total"]
        state["constraints"]["max_total"] = None
    _merge_constraints(state, p)

    # 2) Alternatives offered last turn can be accepted with "yes" / "the first one".
    if state["awaiting"] == "choose_offer" and state.get("offers"):
        pick = _pick_offer(text, state["offers"])
        if pick:
            state["awaiting"], state["offers"] = None, []
            out = await turn.tool("add_to_cart", {"dish_id": pick["dish_id"], "quantity": pick.get("quantity", 1),
                                                  "replace_cart": True})
            if out.ok:
                await _auto_preview(turn)
            else:
                await turn.say(f"I couldn't add that: {(out.error or {}).get('message', '')}")
            return
        if is_negative(text):
            state["awaiting"], state["offers"] = None, []
            await turn.say("Okay. Tell me what you'd like instead.")
            return
    if state["awaiting"] == "choose_restaurant" and state.get("restaurant_options"):
        opts = state["restaurant_options"]
        t = text.lower().strip()
        name = None
        if is_affirmative(t) or t in {"1", "first", "the first one"}:
            name = opts[0]
        else:
            for i, o in enumerate(opts):
                if o.lower() in t or t == str(i + 1):
                    name = o
        if name:
            state["awaiting"], state["restaurant_options"] = None, []
            from .rule_agent import _from_restaurant

            await _from_restaurant(turn, name, state.get("pending_qty") or 1, None)
            if turn.cart_mutated and not turn.preview_shown:
                await _auto_preview(turn)
            return
        state["awaiting"], state["restaurant_options"] = None, []
    state["offers"] = [] if state["awaiting"] != "choose_offer" else state["offers"]
    if state["awaiting"] in ("choose_offer", "clarify", "budget_ok"):
        state["awaiting"] = None

    # 3) Ask one clarifying question when there is nothing to act on.
    if p.greeting and not has_food_term(text):
        await turn.say(clarifying_question(turn))
        state["awaiting"] = "clarify"
        return
    if p.edit in ("set_qty", "swap", "remove", "add_more", "alternative"):
        cart = await turn.tool("view_cart")
        if cart.ok and not cart.data["items"]:
            state["clarify_count"] += 1
            what = {"set_qty": f"{p.edit_qty or 'more'} of what", "swap": "swap what",
                    "remove": "remove what"}.get(p.edit, "change what")
            await turn.say(turn.ask(f"Your cart is empty, so I'm not sure what you mean. {what.capitalize()}? "
                                    "Tell me the dish (and restaurant, if you have one in mind)."))
            state["awaiting"] = "clarify"
            return
    if C.is_vague(p, has_food_term(text)) and state["clarify_count"] < 1:
        state["clarify_count"] += 1
        await turn.say(clarifying_question(turn))
        state["awaiting"] = "clarify"
        return

    # 4) Plan with guarded tools.
    use_llm = (mode or ("llm" if settings.llm_enabled else "rules")).startswith("llm")
    if use_llm:
        from .llm_agent import run_llm

        await run_llm(turn, text)
    else:
        from .rule_agent import run_rules

        await run_rules(turn, text)

    if not turn.asked_question:
        state["clarify_count"] = 0

    # 5) Always end a cart change with a preview, then wait for yes.
    if turn.cart_mutated and not turn.preview_shown and not turn.asked_question:
        await _auto_preview(turn)
    elif turn.preview_shown and turn.last_preview and not turn.preview_said:
        turn.preview_said = True
        await turn.say(preview_text(turn.last_preview))


async def _auto_preview(turn: Turn) -> None:
    out = await turn.tool("preview_order")
    if out.ok:
        turn.preview_said = True
        soft = turn.constraints.get("soft_total")
        extra = f"\n(That's above the ₹{soft} you mentioned earlier.)" if soft and out.data["total"] > soft else ""
        await turn.say(preview_text(out.data) + extra)
    elif out.error and out.error.get("error_code") == "OVER_STATED_BUDGET":
        turn.state["awaiting"] = "budget_ok"
        await turn.say(turn.ask(
            f"That comes to ₹{out.error.get('total')}, over the ₹{turn.constraints['max_total']} you mentioned. "
            "Should I find something cheaper, or tell me a new budget?"))
    elif out.error and out.error.get("error_code") == "CART_EMPTY":
        await turn.say("Your cart is empty now.")
    else:
        await turn.say(f"I couldn't prepare the preview: {(out.error or {}).get('message', 'unknown error')}")


async def _place(turn: Turn) -> None:
    state = turn.state
    out = await turn.place_confirmed()
    if not out.ok:
        code = (out.error or {}).get("error_code")
        state["awaiting"], state["pending"], state["high_value_token"] = None, None, None
        if code in {"CONFIRMATION_EXPIRED", "CART_CHANGED", "CONFIRMATION_USED"}:
            await turn.say("That preview expired or the cart changed, so I didn't place anything. Here's a fresh "
                           "preview:")
            await _auto_preview(turn)
        else:
            await turn.say(f"I couldn't place the order: {(out.error or {}).get('message', '')}")
        return
    data = out.data
    if data["status"] == "NEEDS_HIGH_VALUE_CONFIRMATION":
        state["awaiting"] = "high_value"
        state["high_value_token"] = data["high_value_token"]
        await turn.emit({"type": "high_value", "total": data["total"]})
        await turn.say(turn.ask(f"Just to be sure: this order is **₹{data['total']}**, above "
                                f"₹{settings.high_value_threshold}. Reply **yes** again to place it, or tell me "
                                "what to change."))
        return
    order = data["order"]
    turn.order_placed = order
    state["awaiting"], state["pending"], state["high_value_token"] = None, None, None
    state["last_order_id"] = order["order_id"]
    state["constraints"]["max_total"] = None
    state["constraints"]["soft_total"] = None
    await turn.emit({"type": "order", "order": order})
    await turn.emit({"type": "cart", "cart": {"items": [], "total": 0, "item_count": 0, "restaurant": None}})
    await turn.say(f"Done! Order **{order['order_id']}** is placed with {order['restaurant']['name']} "
                   f"(₹{order['total']}). It should reach you in about {order['eta_minutes']} minutes, and I'll post "
                   "live updates here.")


def _pick_offer(text: str, offers: list) -> dict | None:
    offers = [o if isinstance(o, dict) else {"dish_id": o, "quantity": 1} for o in offers]
    t = text.lower().strip()
    if is_affirmative(t) or any(w in t for w in ("first", "1st", "pehla")) or t in {"1", "one"}:
        return offers[0]
    for idx, words in ((1, ("second", "2nd", "2", "two", "dusra")), (2, ("third", "3rd", "3", "three", "teesra"))):
        if len(offers) > idx and any(w == t or f" {w}" in f" {t}" for w in words):
            return offers[idx]
    for o in offers:
        if o["dish_id"].lower() in t:
            return o
    return None
