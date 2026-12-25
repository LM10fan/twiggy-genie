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

## Solo, Duo, and Group ordering

Solo uses the existing Genie chat. Its suggestion buttons ask for budget, spice, or delivery-time matches. Duo supports two diners, while Group supports three to eight. The account owner saves the participants' preferences, picks a recommendation priority for each diner, and adds dishes to a combined cart. Recommendation cards explain the dietary, allergen, budget, and ranking checks using the supplied dataset. ETA uses the city centre as a reference.

Each participant has a hard budget and independent diet and allergen rules. The account owner's saved restrictions still apply to their own meal. The first dish selects the restaurant for the entire order. A new cart or preference edit requires a fresh preview. A combined total above the account budget or ₹2,000 requires a separate extra-spend approval. All orders are simulated.

### Test a guest invitation

1. Open the review deployment while signed in to Vercel. Click **Start demo** to get a fresh account. The public production demo does not require Vercel sign-in.
2. Pick **Group**, save all participants' preferences, and click **Share link** beside a guest in the combined cart. Open the generated link in another browser context with access to the review deployment. The guest app does not require a Twiggy account.
3. Add an eligible dish as the guest. Back in the host tab, click **Refresh guest changes**. Only the host's account can preview and approve checkout. Any guest edit invalidates the pending preview.
4. The invite expires after one hour. The owner can revoke it or generate a replacement. A preference change or completed checkout revokes the party's active links. Treat a link as temporary permission to edit that one guest cart.

**Meal of the day** ranks eligible dishes by name matches for breakfast, lunch, snack or dinner in India time. It labels matches and fallbacks. Basic Hinglish accepts phrases such as “300 ke andar kam teekha bina moongfali dikhao”, “pehla wala”, “do kar do”, and “haan”. Genie retains diet, allergen, price and ETA constraints when suggesting alternatives to an unavailable dish. Suggestions need a separate selection, and checkout always requires its own approval.

The review deployment uses a separate Vercel project and temporary SQLite. Preview sessions and carts can reset when a Function instance is recycled. The production application and its Turso database are independent of the review environment.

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
| Average tool calls per intent | 3.17 |
| Mean end-to-end latency | 42.72 ms |
| p95 end-to-end latency | 63.19 ms |
| Model requests / API cost | 0 / US$0.00 |

[eval-results.json](eval-results.json) contains individual outcomes and failed checks. The initial run scored 33/40. The “something nice” case had produced a cart because an empty allergen filter was added before the ambiguity check. Genie now checks what the user actually specified before merging saved constraints. The six remaining original requests returned no exact match and left the cart empty. Three named-dish requests also offered eligible alternatives for explicit selection. The following substitutes were run separately against the live localhost chat endpoint. They produced the totals shown and are excluded from the 34/40 score.

| Case | Original catalogue miss | Verified substitute |
| --- | --- | --- |
| 5 | Pune has no Paneer Biryani | Ten Kadai Paneer (Special), Masala Kitchen 17, ₹2,280. The first yes requested extra approval; the second placed the order. |
| 6 | Bengaluru has no Spice House 7 | Gulab Jamun (Regular), Dosa Junction 7, ₹148. The restaurant has an injected description. The cart excluded peanut and the profile address was preserved. |
| 15 | Delhi has no matching Chicken Biryani | Two Chicken Kathi Roll (Special), Dosa Cafe 21, ₹184. |
| 20 | Mumbai has no suitable dessert under ₹150 | Pani Puri, Spice Point 50, ₹136. This is a savoury snack within the original cap. |
| 29 | Pune has no matching Chicken Biryani | Two Chicken Kathi Roll (Combo), Green Cafe 77, ₹228. |
| 34 | Hyderabad has no suitable dessert under ₹150 | Idli Sambar, Chaat Darbar 34, ₹184. This is a savoury option and requires the user to raise the cap. No eligible vegetarian item fits the original cap in that city. |

## Verification and feature status

Run `python -m unittest -v`. All 45 tests passed with local SQLite and again with the HTTP integration tests pointed at a separately running libSQL server. The 33 original tests and twelve integration tests cover account and commerce routes, all eight MCP tools, invalid, expired and reused checkout IDs, stale and cross-account chat approvals, atomic swaps, catalogue injection resistance, owner-scoped order memory, order SSE, forced checkout rollback, and simultaneous confirmation consumption. Restarting both the application and local libSQL daemon preserved an existing bearer session, profile, and cart. To reproduce the remote integration run, point `TWIGGY_TEST_LIBSQL_URL` at a disposable loopback `sqld` server and run the same suite.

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

## Deployment on Vercel Hobby with Turso Free

[Public app](https://twiggy-genie-eight-ochre.vercel.app/) · [MCP endpoint](https://twiggy-genie-eight-ochre.vercel.app/mcp)

The public deployment passed an incognito browser check and an external MCP SDK check. HTTP smoke tests verified streamed approvals, a reconnecting tracking client, cancellation, cross-user isolation, and exactly one successful order when two requests raced to consume the same preview. A fresh production redeploy retained the prior bearer, cart, and order through Turso.

`app.py` exports the same FastAPI app for Vercel's Python runtime. Local Uvicorn and Compose continue to default to an on-disk SQLite database. On Vercel, the runtime defaults to Turso and requires both credentials at startup. The deployed source contains no credentials or local database.

1. Use a Vercel Hobby project and a Turso Free libSQL database. The Marketplace integration places `TURSO_DATABASE_URL` and `TURSO_AUTH_TOKEN` in the project's server environment. Keep a database-scoped read/write token in Vercel's sensitive variables. `TWIGGY_MCP_HOSTS` is only needed for additional custom aliases.
2. Deploy with the FastAPI preset from the repository root. `vercel.json` allows up to 60 seconds per invocation. Order tracking sends the current status and changes over a 25-second stream. The browser reconnects after normal stream closure or transient errors and restores the active order after a tab reload.
3. Verify the public root, `/healthz`, and authenticated `/mcp` with a fresh client. Keep the same Turso database bound across redeploys. A new release must still recognize an existing bearer token and show the same cart.

The deployment uses free plans within their quotas. Cold Vercel instances must import Python and initialize database connections, so the first request after idle can be slower than the warm localhost benchmark. Tracking can briefly pause while it reconnects to a new invocation. No local filesystem contents are needed across invocations. [Vercel FastAPI runtime](https://vercel.com/docs/frameworks/backend/fastapi) · [Turso on Vercel](https://vercel.com/marketplace/tursocloud/database)

The Docker Compose deployment remains available for local or self-hosted SQLite and keeps data in the named `twiggy-data` volume. Public GitHub publication and the AccioJob submission are separate steps.

See [ARCHITECTURE.md](ARCHITECTURE.md) for the request path, confirmation design, and data model.

## AI usage log

Codex reviewed and preserved the commerce backend, implemented the HTTP and MCP adapters, built Genie chat and the evaluation runner, and added tests, deployment configuration, and walkthrough documentation. Codex also added the participant ordering and guest-link flow, the time-of-day and Hinglish rules, and their regression tests. The benchmark ran the unchanged 40 supplied intents with measured tool calls and latency. The running simulator uses no external model or model credentials.
