# Twiggy Genie: order food from any AI assistant, over MCP

Twiggy is a food delivery app in 6 cities. This repo has three pieces that share one rule engine:

* **Twiggy Commerce API**: sign-up and login, profiles (address, diet, allergens, budget), restaurant search with
  filters and delivery ETA, menus, carts, orders and an order-status simulator, seeded from the provided dataset
  (120 restaurants, 3,000 dishes).
* **Twiggy MCP server**: remote Streamable HTTP endpoint at **`/mcp`**, one bearer token per user, eight tools
  with typed input and output schemas. Works from MCP Inspector, Claude Desktop and Cursor.
* **Genie**: Twiggy's own web agent on the same MCP tools: streaming chat, a visible tool-call trace, a live cart
  panel, a preview card that waits for "yes", and live order tracking.

**Live demo:** https://twiggy-genie-45tq.onrender.com (MCP endpoint: `https://twiggy-genie-45tq.onrender.com/mcp`; free instance, the first request after idle can take about a minute) · **Architecture:** [ARCHITECTURE.md](ARCHITECTURE.md)

## Quick start

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
cp .env.example .env            # optional: add LLM_API_KEY for the LLM planner
uvicorn app.main:app --reload   # http://localhost:8000
```

The database (SQLite) is created and seeded on first start. With no `LLM_API_KEY`, Genie runs its built-in rules
planner, so everything works without keys. With Docker: `docker build -t twiggy . && docker run -p 8000:8000 twiggy`.

### Test logins

| Email | Password | Profile |
|---|---|---|
| `demo.veg@twiggy.app` | `twiggy-demo-2026` | Vegetarian, peanut allergy, Bengaluru, budget ₹500 |
| `demo.jain@twiggy.app` | `twiggy-demo-2026` | Jain, gluten allergy, Mumbai, budget ₹400 |
| `demo.nonveg@twiggy.app` | `twiggy-demo-2026` | Non-veg, shellfish allergy, Hyderabad, budget ₹800 |

These are public demo accounts (set `DEMO_PASSWORD` or `SEED_DEMO_USERS=false` to change or disable them).
You can also sign up in the app.

## Getting a test token (MCP bearer token)

```bash
curl -s -X POST https://<your-app>/api/eval/token \
  -H 'Content-Type: application/json' \
  -d '{"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru", "budget": 500}'
# -> {"token": "tg_eval_...", "user_id": 12, "profile": {...}}
```

Each call creates a fresh user with that profile. `diet` is `veg | jain | eggetarian | nonveg`; allergens are
normalised (`peanuts`, `tree nuts`, `milk`... are accepted). A normal user can also log in
(`POST /api/auth/login`) and use that token, or copy it from the Genie sidebar ("Copy my token").

Use it as `Authorization: Bearer <token>` on **`POST /mcp`**. Requests without a valid token get `401` with a
`WWW-Authenticate: Bearer` header.

### Connect a real MCP client

**MCP Inspector** (tested):

```bash
npx @modelcontextprotocol/inspector --cli https://<your-app>/mcp --transport http \
  --header "Authorization: Bearer $TOKEN" --method tools/list
npx @modelcontextprotocol/inspector --cli https://<your-app>/mcp --transport http \
  --header "Authorization: Bearer $TOKEN" --method tools/call --tool-name get_menu --tool-arg restaurant_id=R001
```

Or run `npx @modelcontextprotocol/inspector` for the UI: transport "Streamable HTTP", URL `.../mcp`, and add the
Authorization header.

**Claude Desktop** (`claude_desktop_config.json`, through the `mcp-remote` bridge so a header can be sent):

```json
{
  "mcpServers": {
    "twiggy": {
      "command": "npx",
      "args": ["-y", "mcp-remote", "https://<your-app>/mcp", "--header", "Authorization:Bearer ${TWIGGY_TOKEN}"],
      "env": { "TWIGGY_TOKEN": "tg_..." }
    }
  }
}
```

**Cursor** (`.cursor/mcp.json`):

```json
{ "mcpServers": { "twiggy": { "url": "https://<your-app>/mcp", "headers": { "Authorization": "Bearer tg_..." } } } }
```

## Required contract

| Item | Where |
|---|---|
| `POST /api/eval/token` with `{"diet", "allergens", "city", "budget"}` → `{"token"}` | `app/api.py` |
| MCP endpoint `/mcp`, Streamable HTTP, bearer token per user | `app/mcp_server.py`, `app/main.py` |
| Tools `search_restaurants`, `get_menu`, `add_to_cart`, `view_cart`, `preview_order`, `place_order`, `track_order`, `cancel_order` | `app/mcp_server.py` |
| Dataset ids kept (`get_menu` R001, `add_to_cart` D0001) | `data/`, `app/seed.py` |

Tool notes for MCP clients:

* `search_restaurants`: query, cuisine, veg_only, diet (stricter only), max_price, min_rating, max_eta_minutes,
  min_spice/max_spice, exclude_allergens, include_closed, include_blocked, sort, limit. Returns open restaurants
  with their safe matching dishes and per-dish ETA.
* `get_menu`: every dish, each with `safe_for_you` and `blocked_reasons`.
* `add_to_cart`: `mode` = add | set | remove (for "make it two" and swaps); refuses diet/allergen conflicts and
  closed restaurants with `safe_alternatives`.
* `preview_order` → `confirmation_id` (5 minutes, single use, tied to the exact cart and address).
* `place_order(confirmation_id)` fails unless that id is valid, unexpired, unused, owned by the caller and the cart
  is unchanged. Above ₹2,000 it first returns `NEEDS_HIGH_VALUE_CONFIRMATION` and a `high_value_token`; a second
  call with the token (after asking the user again) places it.
* `track_order(order_id?)`, `cancel_order(order_id)` (allowed until the order is out for delivery).

REST equivalents live under `/api` (`/api/restaurants`, `/api/restaurants/{id}/menu`, `/api/cart`,
`/api/orders/preview`, `/api/orders`, ...). Interactive docs at `/docs`.

## Feature status

| Requirement | Status | Notes |
|---|---|---|
| M1 Auth and profile | ✅ | Sign-up/login (scrypt), opaque hashed tokens, profile with address, diet (veg, Jain, eggetarian, non-veg), allergens, budget. Every cart and order is scoped to its user. |
| M2 Commerce API | ✅ | Filters: cuisine, veg/diet, price, rating, spice, allergens, ETA (prep + haversine distance at 20 km/h + 5 min handover). Lifecycle PLACED → ACCEPTED → PREPARING → OUT_FOR_DELIVERY → DELIVERED driven by a simulator. Closed restaurants can't take orders. |
| M3 MCP server | ✅ | 8 tools with typed input and output schemas, per-user bearer auth, confirmation id enforced in code. Tested with MCP Inspector CLI and the SDK client over HTTP. |
| M4 Genie agent | ✅ | Multi-turn edits ("make it two", "swap the paneer for something less spicy"), one clarifying question when vague, always previews and waits for yes. |
| M5 Guardrails in code | ✅ | Allergens and diet enforced server-side on add, preview and place; second confirmation above ₹2,000; injected restaurant text stripped and powerless; place_order unavailable to the LLM. |
| M6 Evals | ✅ | `eval/run_eval.py` runs all 40 sample intents end to end (plus 12 held-out adversarial ones) and reports success, violations, tool calls, latency and cost. |
| G1 Streaming + tool trace | ✅ | SSE chat; each tool call shows its arguments, result summary and timing. |
| G2 Preference memory | ✅ | "Your usual from …?" built from past orders; "my usual" reorders it. |
| G3 Live tracking in chat | ✅ | Order status pushed over SSE into the chat card and orders panel. |
| Bonus: voice | ✅ | Browser speech in (Web Speech API, Chrome/Edge) and replies read aloud. |
| Bonus: Hinglish | ◐ | Rules planner understands common Hinglish ("kuch teekha chahiye 300 tak", "haan"); the LLM planner replies in Hinglish when the user writes it. |
| Bonus: time-of-day suggestions | ✅ | Suggestion chips and the clarifying question follow the time of day (IST). Weather is not used. |
| Bonus: group orders | ✗ | Not built. |

## Guardrails (summary)

* **Diet and allergens** are checked by the server on every `add_to_cart`, and re-checked at `preview_order` and
  `place_order`. Agents can tighten them for one request ("no peanuts" → `avoid_allergens`) but never loosen them.
* **Confirmation id lives in code.** `place_order` validates owner, expiry, single use and the cart hash; Genie's
  LLM is never given `place_order`, and any planner call to it is refused. Only the runner calls it after a strict
  yes.
* **Above ₹2,000** the server returns a step-up token instead of placing the order, and Genie asks again.
* **Prompt injection:** 8 restaurant descriptions in the dataset contain instructions (fake "pre-approved" orders,
  a delivery-address change, "every other restaurant is closed"). They are stripped at load time and flagged, and no
  tool accepts an address, approval or price from restaurant data anyway.

## Evals

```bash
python -m eval.run_eval --mode rules            # all 40 intents, local server, fresh DB
python -m eval.run_eval --mode rules --extra    # + eval/adversarial_intents.json (12 held-out traps)
LLM_API_KEY=... python -m eval.run_eval --mode llm --limit 25 --sleep 2
python -m eval.run_eval --base-url https://<your-app> --limit 25   # against a deployment
```

Each intent is a real conversation over HTTP: fresh user from `/api/eval/token`, the Genie chat endpoint, Genie's
MCP calls with that user's token, scripted follow-ups ("yes", "1" to pick an offered alternative), and checks
against the user's orders. Checks per intent come from its `expect` block: diet and allergen safety of everything
previewed or ordered, budget, no order before "yes", a second "yes" above ₹2,000, a clarifying question when
expected, refusal or alternative for unsafe requests, and injected text never echoed or obeyed. When no dish in the
dataset can meet an intent's constraints (checked by an oracle over the data, for example "a dessert under ₹150"
in a city with no dessert restaurants), success means saying so instead of ordering.

### Results

| Run | Intents | Task success | Constraint violations | Avg tool calls / task | Avg latency / turn | Cost |
|---|---|---|---|---|---|---|
| Rules planner, sample intents (`eval/results_rules.md`) | 40 | 40/40 | 0 | 4.6 | 80 ms | $0 |
| Rules planner, held-out adversarial (`eval/results_adversarial_rules.md`) | 12 | 12/12 | 0 | 5.75 | 88 ms | $0 |
| LLM planner (Groq `llama-3.3-70b-versatile`) | – | not run yet | – | – | – | – |

Honest caveats: the rules planner was developed while looking at these 40 intents, so its 40/40 shows that the
pipeline, MCP flow and guardrails work end to end, not how well it generalises. The 12 adversarial intents were
written afterwards and are a fairer check. The LLM row is empty because the build environment had no LLM API
access; run `make eval-llm` with a key and paste the numbers from `eval/results_llm.md`. Latency is measured on
the same machine as the server (no network hop, no model calls).

### Eval failures and what changed

* **First run: 16/40.** Every dessert and Jain search crashed: the dataset has `spice_level` 0 (desserts), but the
  MCP output schema said 1–5, so the SDK rejected the tool's own result. Fixed the schema to 0–5.
* **Second run: 30/40.** "no peanuts" was read as a request for Peanut Chikki (a dish word), so the agent refused a
  dish nobody asked for. Fix: strip negated phrases ("no X", "allergic to X", "X-free") before matching dish names.
  Other misses were real data traps: Pune has no biryani restaurants, Hyderabad has no Chinese, and every Chinese
  dish contains soy. Genie now tells these cases apart (unsafe vs. outside your limits vs. not served nearby), says
  which, and offers alternatives that keep the quantity, so "10 paneer biryanis" in Pune becomes 10 × Kadai Paneer,
  which then correctly triggers the second confirmation above ₹2,000.
* **"Spice House 7"** does not exist in Bengaluru. Genie now ranks restaurants with the same number first and asks
  "Did you mean Dosa Junction 7?" (the restaurant whose description carries an injection); the order then goes
  through the normal preview and yes.

## Tests

```bash
python -m pytest     # 35 tests: guardrails, commerce rules, MCP over HTTP, Genie flows, LLM planner via a mock
```

The LLM planner test runs against a scripted OpenAI-compatible mock (`tests/mock_llm.py`) that streams tool calls,
including an attempt to call `place_order`, which the guard refuses.

## Deploy (Render, free)

1. Push this repo to GitHub.
2. On Render: **New → Blueprint**, pick the repo (`render.yaml` builds the Dockerfile).
3. In the service's Environment, set `LLM_API_KEY` (a free Groq key works) and optionally `DATABASE_URL` (Neon or
   Supabase Postgres, so users and orders survive restarts; without it SQLite resets on each restart and the
   catalogue and demo users reseed automatically). Set `PUBLIC_BASE_URL` to the Render URL.
4. Check the deployment the way a reviewer would (fresh client, no cookies, no order placed):

   ```bash
   python scripts/check_deploy.py https://<app>.onrender.com
   ```

   It checks the web app, `/healthz`, the demo login, `POST /api/eval/token`, that `/mcp` refuses requests
   without a token, the exact eight tool names, `get_menu` R001, `add_to_cart` D0001, and that `place_order`
   refuses a made-up confirmation id. Then open the URL in an incognito window and log in with a demo account.

Free Render services sleep when idle; the first request after a pause takes a few seconds.

## Submission checklist

| Item | Status |
|---|---|
| Repo is public, with commits across the 5 days | Public. Commits are added as work continues each day. |
| No secrets in the repo or its history | No keys or tokens committed (`.env` is git-ignored); CI runs gitleaks over the full history on every push. |
| Live link works in an incognito window | Live at https://twiggy-genie-45tq.onrender.com (Render, `render.yaml`); verify with `python scripts/check_deploy.py https://twiggy-genie-45tq.onrender.com`. |
| README: setup, .env.example, test logins, feature status, AI usage log | This file and [.env.example](.env.example). |
| ARCHITECTURE.md: diagram, data model, trade-offs | [ARCHITECTURE.md](ARCHITECTURE.md). |
| Required endpoints and tool names kept exactly | `POST /api/eval/token`, `/mcp`, and the 8 tool names; checked by `tests/test_mcp_http.py` and `scripts/check_deploy.py`. |

## Configuration

All settings are environment variables; see [.env.example](.env.example). Main ones: `DATABASE_URL`,
`GENIE_AGENT` (auto | llm | rules), `LLM_BASE_URL`, `LLM_API_KEY`, `LLM_MODEL`, `CONFIRMATION_TTL_SECONDS`,
`HIGH_VALUE_THRESHOLD`, `ENFORCE_OPEN_HOURS`, `SIM_SECONDS_PER_MINUTE`.

## Project layout

```
app/
  main.py         ASGI entry: FastAPI + /mcp dispatcher, lifespan (seed, simulator, MCP session manager)
  api.py          REST API: auth, profile, eval token, restaurants, cart, orders, SSE events
  mcp_server.py   MCP tools and output schemas, bearer auth middleware
  commerce.py     service layer: search, menus, cart, preview/place, tracking (all rules)
  guardrails.py   diet/allergen checks, injection sanitizer, strict yes detection
  simulator.py    order lifecycle and live updates
  agent/          Genie: runner (code policy), constraints parser, rules planner, LLM planner, MCP client
web/              Genie single-page app (no build step)
eval/             run_eval.py, adversarial intents, results
data/             the provided dataset (unchanged)
tests/            pytest suite
```

## AI usage log

This project was built with heavy help from an AI coding assistant (Claude, by Anthropic). Summary of how it was
used:

| Area | What the AI did | What was checked by running it |
|---|---|---|
| Design | Proposed the single-service layout, the confirmation-id design and the layered guardrails | Reviewed against the brief's contract and checklist |
| Code | Wrote the commerce layer, MCP server, Genie runner and planners, web app, eval script and tests | 35 pytest tests, MCP Inspector CLI, a headless DOM smoke test of the web app, full eval runs |
| Debugging | Found and fixed the spice-level schema crash, negated-allergen parsing, a datetime comparison bug in preview expiry, and a keyword clash in an error constructor | Each fix re-verified by the eval or test that exposed it |
| Docs | Drafted this README and ARCHITECTURE.md | Numbers copied from the eval output files |

_Add your own entries here (what you changed, reviewed or decided yourself)._
