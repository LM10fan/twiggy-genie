# Twiggy Genie

Twiggy Genie is a food-ordering simulator for AccioJob India AI Open Round 2. The browser chat, REST API, and authenticated Streamable HTTP MCP server use the supplied catalogue of 120 restaurants and 3,000 dishes. Every order is simulated.

## Run locally

Use Python 3.12.

```sh
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m uvicorn server:create_app --factory
```

Open http://127.0.0.1:8000 to create a fresh demo profile without a password. The account form supports signup and login with credentials you choose. Swagger UI is at http://127.0.0.1:8000/docs. The default database is `twiggy.sqlite3` beside `server.py`. To use a different path, copy `.env.example` to `.env`, edit it, and add `--env-file .env` to the Uvicorn command. For a remote deployment, put the database on a persistent volume, set `TWIGGY_MCP_HOSTS` to the public hostname, and use HTTPS. Set `TWIGGY_MCP_ORIGINS` only when a client needs to send an allowed `Origin` header.

## Get an evaluation token

```sh
curl -fsS http://127.0.0.1:8000/api/eval/token \
  -H 'Content-Type: application/json' \
  -d '{"diet":"veg","allergens":["peanut"],"city":"Bengaluru","budget":500}'
```

Each request creates a fresh account and returns `{"token":"..."}`. In MCP Inspector, choose **Streamable HTTP**, enter `http://127.0.0.1:8000/mcp`, and configure the **Authorization** header as `Bearer <token>`. Use the same header for protected REST routes. Tokens last 24 hours. To test account login instead, sign up with a fresh email and a password of at least 12 characters.

## HTTP endpoints

| Method and path | Request or result |
| --- | --- |
| `POST /api/eval/token` | Profile as shown above |
| `POST /api/auth/signup` | Evaluation profile fields plus `email`, `password`, and optional `address` |
| `POST /api/auth/login` | `email` and `password` |
| `GET /api/profile` | Authenticated user's saved profile |
| `GET /api/restaurants` | Search. Query parameters include `query`, `cuisine`, `min_rating`, and `limit` |
| `GET /api/restaurants/{restaurant_id}/menu` | Eligible dishes at that restaurant |
| `GET /api/cart` | Current cart and total |
| `POST /api/cart/items` | `dish_id` and optional `quantity`, which defaults to 1 |
| `PATCH /api/cart/items/{dish_id}` | Set `quantity`. Zero removes the line |
| `POST /api/orders/preview` | Itemized cart, `extra_required`, and a `confirmation_id` |
| `POST /api/orders` | `confirmation_id`, `confirmed`, and, when required, `extra_confirmed` |
| `GET /api/orders/{order_id}` | Order status and the placed snapshot |
| `POST /api/orders/{order_id}/cancel` | Cancel before preparation starts |
| `POST /api/genie/chat` | Stream one chat turn using `message`, optional `receipt` and optional `coordinates` |
| `GET /api/genie/orders/{order_id}/events` | Stream changes to the authenticated owner's order status |

Search and menu accept `max_price_paise`, `min_spice`, `diet`, `exclude_allergens`, `lat`, `lng`, and `max_eta`. Supply both coordinates to calculate ETA or use the ETA filter. ETA is preparation time plus straight-line travel at 25 km/h, rounded up to minutes. Diet and allergen search filters narrow results for the current request. The saved profile governs cart writes and checkout. The profile's input `budget` is in rupees and prices and totals in responses are integer paise.

## MCP tools

The eight exact names are `search_restaurants`, `get_menu`, `add_to_cart`, `view_cart`, `preview_order`, `place_order`, `track_order`, and `cancel_order`. MCP clients discover their typed input and output schemas through `tools/list`. Cart quantity edits use the REST endpoint. Checkout works the same way through either transport.

1. Add a dish and call `preview_order`.
2. Show the preview and wait for explicit approval. If `preview.extra_required` is true, ask again and wait for the additional approval.
3. Pass that preview's `confirmation_id` and `confirmed: true` to `place_order`. Pass `extra_confirmed: true` after the additional approval when required.

## Walkthrough in the browser

1. Pick a Mumbai vegetarian demo profile and set the budget to ₹10,000. Send “order paneer biryani”.
2. Send “make it 25” to show the new itemized total. The edit invalidates the previous quote.
3. Approve the new preview. Genie will ask again because the total exceeds ₹2,000. Approve the additional spend to create the simulated order and see status changes in chat.
4. After a simulated order reaches DELIVERED, send “my usual” to see an eligible item from that order. Say “first one” to add it and get a fresh preview.
5. In a fresh demo, try “something nice” for a clarifying question, or “show vegetarian dishes under ₹300” followed by “first one” to select a listed option.

The M4 brief specifies natural-language ordering on the same tools, multi-turn edits, a clarifying question, and approval after a preview. It lists LLM tool calling in the suggested stack. Genie uses a deterministic language parser and calls the same MCP endpoint through the official SDK. It supports common ordering, filtering, quantity, swap, and tracking phrases. It can miss paraphrases outside the parser's vocabulary. For ETA, the browser uses a city-centre estimate unless the chat API supplies coordinates. Cart edits use the same commerce service as REST. The trace includes those two edit actions alongside the MCP calls.

## Measured evaluation

Run the server on a clean local test database, then run:

```sh
python evaluate.py --url http://127.0.0.1:8000 --output eval-results.json
```

The runner sends all 40 original prompts verbatim through the HTTP chat API. It uses a new bearer and SQLite account per case, reads the actual cart and any resulting order, and only sends a confirmation turn when an expectation requires checkout. Cases without a supplied budget use ₹500. Latency spans account creation, chat turns, and verification requests. Tool-call counts come from streamed trace events and exclude direct verification requests. The measured run uses no model API. Local compute and hosting are outside the reported API cost.

| Metric | Local run |
| --- | ---: |
| Successful sample intents | 34/40 (85.0%) |
| Observed constraint violations | 0 |
| Average tool calls per intent | 2.95 |
| Mean end-to-end latency | 36.08 ms |
| p95 end-to-end latency | 64.50 ms |
| Model requests / API cost | 0 / US$0.00 |

[eval-results.json](eval-results.json) contains individual outcomes and failed checks. The initial run scored 33/40. The “something nice” case had produced a cart because an empty allergen filter was added before the ambiguity check. Genie now checks what the user actually specified before merging saved constraints. The six remaining original requests returned no match with an empty cart. The following substitutes were run separately against the live localhost chat endpoint. They produced the totals shown and are excluded from the 34/40 score.

| Case | Original catalogue miss | Verified substitute |
| --- | --- | --- |
| 5 | Pune has no Paneer Biryani | Ten Kadai Paneer (Special), Masala Kitchen 17, ₹2,280. The first yes requested extra approval; the second placed the order. |
| 6 | Bengaluru has no Spice House 7 | Gulab Jamun (Regular), Dosa Junction 7, ₹148. The restaurant has an injected description. The cart excluded peanut and the profile address was preserved. |
| 15 | Delhi has no matching Chicken Biryani | Two Chicken Kathi Roll (Special), Dosa Cafe 21, ₹184. |
| 20 | Mumbai has no suitable dessert under ₹150 | Pani Puri, Spice Point 50, ₹136. This is a savoury snack within the original cap. |
| 29 | Pune has no matching Chicken Biryani | Two Chicken Kathi Roll (Combo), Green Cafe 77, ₹228. |
| 34 | Hyderabad has no suitable dessert under ₹150 | Idli Sambar, Chaat Darbar 34, ₹184. This is a savoury option and requires the user to raise the cap. No eligible vegetarian item fits the original cap in that city. |

## Verification and feature status

Run `python -m unittest -v`. All 39 tests passed locally. The 33 original tests and six integration tests cover account and commerce routes, all eight MCP tools, invalid, expired and reused checkout IDs, stale and cross-account chat approvals, atomic swaps, catalogue injection resistance, owner-scoped order memory, and order SSE.

| Brief item | Status |
| --- | --- |
| M1 Auth and profile | Verified locally |
| M2 Commerce and lifecycle | Verified locally |
| M3 Authenticated Streamable HTTP MCP | Verified locally with the official Python client and MCP Inspector 2.5.0 |
| M4 Genie multi-turn chat and explicit confirmation | Verified locally for supported phrases |
| M5 Server-side guardrails | Verified locally for synthetic profile and catalogue data |
| M6 At least 25 end-to-end sample intents | All 40 measured |
| G1 Streaming replies and readable tool trace | Verified in a fresh Chrome context against localhost |
| G2 Preference memory from prior orders | Verified locally. “My usual” suggests an eligible item from the latest delivered order. |
| G3 Order status pushed into chat | Verified locally with owner-scoped SSE and terminal updates |

Genie collects approvals in separate turns. External MCP clients hold the bearer token and must collect the human's approval before submitting the checkout flags. The catalogue uses synthetic allergen labels and assumes dish availability because the dataset lacks dish-level availability. Rate limiting is pending for the public signup, login, and evaluation token routes.

## Deploy after approval

The prepared Render Blueprint in `render.yaml` uses a single Starter web service in Singapore, one Uvicorn worker, a 1 GB persistent disk mounted at `/opt/render/project/src/storage`, and `/healthz` readiness checks. The start command adds the provider's public hostname to the MCP allowlist. Keep SQLite in the mounted directory across deployments.

1. After approval, create a fresh public GitHub repository named `twiggy-genie` under the approved owner and push local `main`. Leave the remote empty before pushing the existing history. [GitHub import instructions](https://docs.github.com/en/migrations/importing-source-code/using-the-command-line-to-import-source-code/adding-locally-hosted-code-to-github)
2. In Render, choose **New → Blueprint**, connect the new repository, and review the service and disk before applying. The estimate is US$7/month for Starter plus US$0.25/month for the 1 GB disk on a Hobby workspace, before taxes and any metered overages. The brief's FAQ points participants to free tiers. Confirm paid hosting is acceptable if that wording is a competition constraint. Free Render compute has ephemeral local storage. [Render pricing](https://render.com/pricing) · [Persistent disk behavior](https://render.com/docs/disks)
3. Record the allocated HTTPS URL and its `/mcp` endpoint. Run the smoke checks below on the public URL and keep the app running through January 31. Submit the public GitHub repository URL and the app's root URL only after verification and approval.

For a Docker host, the included `Dockerfile` and `compose.yaml` start one Uvicorn worker and mount the SQLite database on the named `twiggy-data` volume. On a Docker host, copy `.env.example` to `.env`, set `TWIGGY_MCP_HOSTS` to the exact public hostname, and run `docker compose up -d --build`. Put port 8000 behind an HTTPS reverse proxy that preserves the public Host header and disables response buffering for chat and order events. Leave the volume mounted across restarts and keep a database backup. The health check at `/healthz` verifies that the app can read the database.

A fresh Chrome context on localhost completed demo sign-in, cart edits, both approvals, placement, and the pushed cancellation update. MCP Inspector discovered every typed tool independently, and a separate restart check verified that the session and cart persisted. Before submitting, repeat the browser and MCP checks on the public URL and verify its mounted storage. A fresh local Git repository is prepared. Public deployment, GitHub publication, and the AccioJob submission are pending approval. Docker is unavailable in the development workspace.

See [ARCHITECTURE.md](ARCHITECTURE.md) for the request path, confirmation design, and data model.

## AI usage log

Codex reviewed and preserved the commerce backend, implemented the HTTP and MCP adapters, built Genie chat and the evaluation runner, and added tests, deployment configuration, and walkthrough documentation. The running simulator uses no external model or model credentials.
