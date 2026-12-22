# Twiggy Genie: architecture

## Overview

One Python service holds three pieces that share a single service layer:

1. **Twiggy Commerce API** (FastAPI, `/api/*`): auth, profiles, restaurants, menus, carts, orders, and the order
   simulator.
2. **Twiggy MCP server** (official MCP Python SDK 2.x, `MCPServer`, Streamable HTTP at `/mcp`): eight tools with
   typed input and output schemas, one bearer token per user.
3. **Genie** (`/` web app + `/api/chat`): Twiggy's own agent. It is an MCP *client* of the server above, using the
   signed-in user's own token, so it goes through exactly the same tools and rules as Claude, Cursor or MCP Inspector.

```mermaid
flowchart LR
  subgraph Clients
    CD[Claude Desktop / Cursor / MCP Inspector]
    WEB[Genie web app<br/>streaming chat, tool trace, live cart]
    TESTS[Hidden tests / eval script]
  end

  subgraph Service["FastAPI + MCP (one process)"]
    AUTH[BearerAuthMiddleware]
    MCP["MCP server /mcp<br/>8 tools, typed schemas"]
    API["REST /api/*<br/>auth, profile, cart, orders, eval token"]
    CHAT["/api/chat (SSE)<br/>Genie turn runner"]
    POLICY["Code policy<br/>constraints, yes-gate, 2nd yes > ₹2,000"]
    PLAN{"Planner"}
    LLM["LLM planner<br/>OpenAI-compatible tool calling"]
    RULES["Rules planner<br/>key-free fallback"]
    SVC["commerce.py service layer<br/>guardrails, confirmation flow"]
    SIM["Order simulator<br/>ticker + SSE pub/sub"]
  end

  DB[(SQLite / Postgres)]
  LLMAPI[(Groq / Gemini / OpenRouter)]

  CD -- "Bearer token" --> AUTH --> MCP
  TESTS -- "POST /api/eval/token" --> API
  TESTS -- "Bearer token" --> AUTH
  WEB --> API
  WEB -- "SSE" --> CHAT
  CHAT --> POLICY --> PLAN
  PLAN --> LLM --> LLMAPI
  PLAN --> RULES
  POLICY -- "MCP client, user's token" --> AUTH
  MCP --> SVC
  API --> SVC
  SVC --> DB
  SIM --> DB
  SIM -- "order_status events" --> WEB
```

## Ordering flow

```mermaid
sequenceDiagram
  participant U as User
  participant G as Genie (code policy)
  participant P as Planner (LLM or rules)
  participant M as MCP server
  participant S as commerce.py

  U->>G: "something spicy under ₹300, no peanuts"
  G->>G: parse constraints (peanut, ₹300) and keep them for the conversation
  G->>P: plan with guarded tools
  P->>M: search_restaurants (+ exclude_allergens added by code)
  P->>M: add_to_cart (+ avoid_allergens, diet added by code)
  M->>S: check diet and allergens, closed restaurant, one restaurant per cart
  G->>M: preview_order (code, after any cart change)
  M->>S: snapshot cart, hash it, create confirmation (5 min, single use)
  G-->>U: preview card, "reply yes"
  U->>G: "yes"
  G->>M: place_order(confirmation_id)   %% only code can call this
  M->>S: owner? unexpired? unused? cart hash unchanged? open? > ₹2,000?
  S-->>M: PLACED (or NEEDS_HIGH_VALUE_CONFIRMATION + token)
  G-->>U: order card, live status over SSE
```

## Data model

| Table | Key columns | Notes |
|---|---|---|
| `users` | id, email (unique), password_hash (scrypt), address_line, city, lat, lng, diet, allergens (JSON), default_budget, is_eval | Profile lives on the user row. |
| `auth_tokens` | user_id, token_hash (SHA-256, unique), kind (`session` / `eval`), expires_at, revoked | Opaque tokens; only hashes are stored. The same token works for REST and MCP. |
| `restaurants` | id (R001…), name, city, cuisine, description (raw), safe_description, description_flagged, lat, lng, rating, open_hours, is_open, price_band | Raw text kept for audit; only `safe_description` is ever returned. |
| `dishes` | id (D0001…), restaurant_id, name, veg_type, jain_friendly, spice_level (0–5), allergens (JSON), price, prep_minutes, rating | Dataset ids kept as is. |
| `cart_items` | user_id, dish_id, quantity, unique(user_id, dish_id) | One cart per user, one restaurant per cart. |
| `confirmations` | id (`cnf_…`), user_id, cart_hash, snapshot, total, high_value, step_up_token, expires_at, used_at | Created by `preview_order`, consumed once by `place_order`. |
| `orders` | id (`TW…`), user_id, restaurant_id, items (JSON snapshot), subtotal, delivery_fee, total, address (JSON), eta_minutes, prep_minutes, status, confirmation_id (unique), placed_at, cancelled_at | Price and address are frozen at placement. |
| `order_events` | order_id, status, at | Timeline: PLACED → ACCEPTED → PREPARING → OUT_FOR_DELIVERY → DELIVERED (or CANCELLED). |
| `chat_sessions` | id, user_id, messages (JSON), state (JSON) | Genie conversation state: pending preview, constraints, offers, LLM history. |

Every cart, confirmation, order and chat query filters by `user_id`; someone else's order or confirmation id
answers exactly like a missing one (no existence leak).

## Key rules and where they live

| Rule | Enforced in | How |
|---|---|---|
| place_order needs a valid preview | `commerce.place_order` | Confirmation must exist, belong to the caller, be unused and unexpired (5 min), and the cart hash (items, quantities, prices, address) must match. A newer preview expires older ones. Single use is an atomic `UPDATE … WHERE used_at IS NULL`. |
| Ask again above ₹2,000 | `commerce.place_order` + Genie | First call returns `NEEDS_HIGH_VALUE_CONFIRMATION` and a `high_value_token`; only a second call with it places the order. Genie needs a second, separate "yes". |
| Never break diet / allergens | `commerce.add_to_cart`, `preview_order`, `place_order` | Checked on add, re-checked at preview and placement (profile edits between steps are caught). Callers may tighten (extra allergens, stricter diet), never loosen. |
| Ignore injected restaurant text | `seed.py` + `guardrails.sanitize_untrusted_text` + design | Instruction-like sentences are stripped at load time and flagged. More importantly, no tool takes an address, price or approval from restaurant data, so even unflagged text has nothing to change. |
| Closed restaurants can't take orders | `geo.restaurant_accepting` | `is_open=false` always blocks add, preview and place. `ENFORCE_OPEN_HOURS=true` also blocks outside `open_hours` (IST). |
| Only the user's yes places an order | Genie `runner.py` | `place_order` is not offered to the LLM at all, and `Turn.tool` refuses it from any planner. Only the runner calls it, after a strict yes (`guardrails.is_affirmative`). |
| Stated limits ("under ₹300", "no peanuts", "I'm vegetarian") | Genie `constraints.py` + `Turn.tool` | Parsed in code each turn, stored for the conversation, and injected into every search, menu and cart call; a preview above the stated budget is withheld. |

## Genie: how it decides to ask or act

The runner decides before any model is involved:

* **Ask** (one question, never two in a row) when the message gives nothing to search on: no dish word from the
  catalogue, cuisine, restaurant name or constraint ("something nice", "I'm hungry"), or when it edits an empty
  cart ("make it two" with nothing in it). The question offers time-of-day suggestions, or the user's usual.
* **Act** otherwise, filling gaps with defaults (best-rated safe dish within budget and ETA) and saying what it
  assumed. If the requested dish is unsafe or not served nearby it refuses that dish, says why, and offers up to
  three safe alternatives (quantities kept).
* **Confirm** always: any cart change ends with `preview_order` and a "reply yes" card.

## Trade-offs

* **One process for API, MCP and agent.** Simplest to deploy on a free tier and keeps one service layer. The cost
  is that the in-process pub/sub for live tracking only works on one instance; scaling out would need Redis or
  Postgres LISTEN/NOTIFY.
* **Stateless Streamable HTTP with JSON responses.** Each MCP request is self-contained (auth read per request
  from headers), so it survives restarts and load balancers. No server-initiated notifications over MCP; live
  updates go to the web app over SSE instead.
* **Static bearer tokens rather than OAuth.** The brief asks for per-user bearer tokens; clients that only speak
  OAuth (some hosted connectors) need `mcp-remote` with a header. Tokens are opaque and hashed at rest.
* **Step-up token instead of MCP elicitation** for orders above ₹2,000. Elicitation support varies between
  clients; a second call with a server-issued token works everywhere and forces the pause into the protocol.
* **Simulator computes status from elapsed time.** Correct after restarts and needs no job queue; a background
  ticker persists events and pushes them live.
* **Rules planner as a fallback.** Genie works with no API key and the eval runs deterministically in CI. It was
  developed against the sample intents, so its 40/40 says the pipeline and guardrails work, not that it
  generalises like an LLM; the held-out adversarial set and the LLM run are the fairer measures.
* **SQLite by default, Postgres by URL.** Zero setup locally; on a free host the SQLite file resets on restart
  (catalogue and demo users reseed automatically). Use Neon/Supabase via `DATABASE_URL` for persistence.
* **Prices include taxes and delivery** (delivery fee 0) so "under ₹300" means the amount paid. **One restaurant
  per cart**, as in real food apps.
* **Open hours not enforced by default.** 12 restaurants open 18:00–02:00; automated tests may run at any hour,
  so only `is_open` blocks orders unless `ENFORCE_OPEN_HOURS=true`.
