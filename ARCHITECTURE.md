# Twiggy Genie architecture and walkthrough

```mermaid
flowchart LR
    Browser["Genie browser"] --> Chat["Chat SSE and order SSE"]
    Chat --> Policy["Genie policy and saved state"]
    Policy --> MCP
    Policy --> Service
    Policy --> Storage
    REST["FastAPI /api"] --> Service
    MCP["FastMCP /mcp"] --> Service
    Service --> Search["search.py and catalogue"]
    Service --> Accounts["accounts.py"]
    Service --> Commerce["commerce.py"]
    Commerce --> Domain["domain.py"]
    Commerce --> Confirmation["confirmation.py"]
    Accounts --> Storage["SQLite locally or Turso libSQL"]
    Commerce --> Storage
    Confirmation --> Storage
```

## Read the request path in this order

1. **`server.py`** starts at `create_app`. `Backend` loads the supplied dataset once and opens a SQLite connection for each operation. The connection context commits successful account operations, rolls back exceptions, and closes the connection. The application lifespan creates the tables and runs the MCP SDK's session manager. REST's bearer dependency rejects missing or invalid credentials. The MCP gateway applies origin checks and verifies bearer credentials before passing initialization, listing, or tool calls to the SDK. Private responses are marked `no-store`.
2. **`api_models.py`** declares the request and response shapes. `ProfileInput.account_fields` uses decimal arithmetic to convert the evaluator's rupee budget to integer paise. Strict checkout booleans reject a string such as `"true"`. Cart-add accepts a positive quantity while cart edits can set zero. The response classes describe which fields come back for menus, populated carts, previews, and order status.
3. **`mcp_tools.py`** registers eight functions. FastMCP derives schemas from their arguments and return types and handles MCP initialization, protocol negotiation, and JSON-RPC. `invoke` reads the transport header from the SDK request context and calls the matching `Service` method. Known rejected operations become MCP tool errors. Stateless Streamable HTTP can serve each request independently because SQLite stores the commerce state.
4. **`service.py`** resolves the bearer token to the account ID and saved profile, then forwards the operation. There is no caller-supplied owner field. Restaurant menus and cart additions are scoped to the account's city.
5. **`search.py`** filters for city, open restaurants, matching cuisine and rating, then checks candidate dishes against the saved diet and allergens. Optional per-search diet and allergen constraints are intersected with the profile rules. The Haversine distance and preparation time give an ETA when coordinates are supplied. Search output deliberately omits catalogue descriptions, which can contain injected instructions.
6. **`commerce.py`** builds the itemized cart snapshot from saved entries and the catalogue. `domain.py` checks ownership, availability, same-restaurant lines, diet, allergen overlap, and totals. Allergen normalization handles common aliases, such as `peanuts` for the catalogue's `peanut`. The extra-confirmation threshold is a total strictly greater than the saved budget or ₹2,000.

## Follow one checkout

- `preview_order` builds a validated server snapshot and uses `confirmation.py` to store a digest, the authenticated owner, the extra-confirmation requirement, and a five-minute expiry. It returns an opaque ID. The database stores its hash.
- A cart edit deletes the owner's existing previews in the same transaction as the edit. Even editing back to the original quantities requires a fresh preview.
- `place_order` requires explicit acceptance and starts a SQLite `BEGIN IMMEDIATE` transaction. It rebuilds and revalidates the snapshot, then attempts a conditional delete of the preview row. The delete checks the ID, authenticated owner, digest, expiry, and additional approval when required.
- Only a successful delete permits order insertion and cart clearing. All three changes commit together. A concurrent request cannot reuse the preview, and a rollback restores the consumed preview if order insertion fails.
- The server enforces the preview conditions. Genie shows the preview and accepts a new turn with its current chat receipt. External MCP clients must collect acceptance before sending the flags. Their bearer credential authorizes tool calls directly.

## SQLite data model and simulator

| Table | Stored data |
| --- | --- |
| `users` | Account ID, optional email, password salt and hash, JSON profile |
| `sessions` | Hash of the bearer token, account ID, expiry |
| `carts` | Account ID plus dish ID as the key, with a quantity |
| `previews` | Hash of confirmation ID, account ID, snapshot digest, expiry, extra-confirmation requirement |
| `orders` | Order ID, account ID, validated snapshot, creation time, cancellation flag |
| `genie_state` | Account ID, conversation constraints, suggestions, current approval stage and receipt, latest order ID |

Order reads compute status from elapsed time. The sequence is `PLACED → ACCEPTED → PREPARING → OUT_FOR_DELIVERY → DELIVERED`, advancing every 30 seconds. Cancelled orders report `CANCELLED`. SQLite keeps the round's prototype easy to run and serializes writes within one persistent database. This setup assumes a single writable database volume. It uses the supplied JSON files as its catalogue and stores user and order state in SQLite.

The transport structure follows the [official MCP Python SDK Streamable HTTP examples](https://github.com/modelcontextprotocol/python-sdk).

## Follow a Genie turn

1. **`web/genie.js`** posts a message with the active session's bearer and receipt. It reads SSE as it arrives and renders cart, tool, approval and text events. User and catalogue strings are assigned through `textContent`.
2. **`genie_routes.py`** checks identity, serializes turns for the owner in the single application worker, and connects an official MCP client to the same application's ASGI transport. Uvicorn does not need a second listener. A queue delivers chat events to the browser while tools run.
3. **`genie_intent.py`** extracts a dish or restaurant name, quantity, cuisine, dietary constraints, allergen exclusions, spice, price, and ETA. A vague request returns one question. Recommendations show choices; an actionable match can add to the cart. The parser takes user input and trusted catalogue identifiers as data and issues only named operations.
4. **`genie.py`** stores ordering constraints and pending state by owner. A list selection, quantity change, or replacement uses the saved cart. An atomic replacement retains line quantity. Before checkout Genie tests the actual preview against the conversation's explicit price cap and restrictions. Checkout never runs as a side effect of parsing “order” or “checkout”.
5. A successful preview produces a fresh browser receipt separate from the MCP confirmation ID. A valid “yes” must include the current receipt. At an elevated total, the first yes rotates the receipt and changes the approval stage. This stops a retried first approval or an older browser tab from acting as the second approval. Commerce independently revalidates the cart at order placement.
6. The browser subscribes to the order SSE endpoint after placement. The server checks ownership, polls the simulator every two seconds, pushes changed status through SSE, and closes the stream on delivery or cancellation. A user who asks for “my usual” gets a suggestion from their latest delivered order. Genie rechecks the current menu and cart constraints before offering the item. The user must select the suggestion and approve a newly issued checkout preview.

The deterministic policy makes local behavior reproducible without model credentials. It has a bounded vocabulary and interprets distances from a city centre when no coordinates were supplied. The in-process per-owner turn lock limits overlap within a warm function. A conditional SQL update keyed by owner and current receipt claims the approval transition across function instances. Commerce still consumes the preview and writes the order in its own atomic database transaction. The typed MCP boundary supports external clients with bearer headers and the competition's eval token route.

## Evaluation decisions

`evaluate.py` runs the original dataset inputs through the same streaming endpoint as the browser. Success requires the expected observable outcome, including a nonempty suitable cart when the intent requires food and separate approvals when the intent requires checkout. A safe refusal can still be a task failure. The synthetic restaurant-injection check uses the named record when it exists. The separate integration case hits a real injected record and verifies the account address stays intact.

For the walkthrough, explain the difference between the first-run ambiguity bug and the six final catalogue misses. The empty allergen filter made a vague request look actionable. Moving the check before saved constraints are merged fixed that case. Catalogue gaps remain safe no-match outcomes, and the substitutes in the README were tested separately.

## Storage and serverless execution

`storage.py` returns a standard SQLite connection for local execution or opens an official libSQL connection directly to the remote primary. All account and commerce SQL is shared. A checkout's `BEGIN IMMEDIATE`, snapshot read, conditional preview delete, order insertion and cart clear run through the same connection. The remote connection commits or rolls back before it closes. Fault injection and concurrent requests test rollback and exactly-once consumption over both storage paths.

A Vercel instance can terminate between requests. App startup creates missing tables, while profiles, bearer sessions, carts, previews, approvals and orders live in Turso. A tracking request authenticates the owner on each connection and reads the current status from its durable order timestamp. The browser opens a fresh SSE request after each bounded stream and suppresses duplicate status messages.

## Participant ordering

`party_routes.py` exposes owner-authenticated party endpoints separately from the existing Solo API and eight tool contracts. `party_carts` stores one draft per account and mode. The backend validates each assigned line against that participant's rules, then enforces one restaurant across the combined cart. Guest restrictions apply to their assigned dishes. Account diet and allergens form a floor for the host's meal. Ingredient metadata describes the synthetic dishes and does not model cross-contact.

`party.py` reuses the existing transaction and confirmation helpers. A preview binds the mode, participant restrictions, revision, prices and assignments. Edits rotate the revision even when the cart is restored to its prior contents. The first approval for an elevated total rotates the receipt. The last approval atomically consumes the preview, inserts the owner-scoped order and clears only the party cart. Solo cart and MCP behavior use their existing paths.

### Shared-link trust boundary

Each invite is a high-entropy, one-hour credential indexed by a SHA-256 digest in `party_invites`. A record scopes the credential to the owner, mode and guest participant index. The raw value is returned once as a URL fragment. The guest client strips the fragment and sends the credential in `X-Twiggy-Invite`; it carries no account bearer, profile or approval receipt. The guest API projects only the assigned participant's preferences, cart items and subtotal. The guest interface has no checkout endpoint. Owner routes still require account bearer authentication.

Guest writes resolve the invite and run the same per-participant budget, diet, allergen and restaurant checks inside one write transaction. Edits rotate the cart revision and invalidate any pending checkout. Invitation rotation, revocation, preference changes and order completion end the previous grant. Guest recommendations use the same eligible dataset as owner recommendations. Time-of-day ranking and the small Hinglish normalization map are deterministic and do not modify catalogue data.
