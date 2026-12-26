# Twiggy Genie

A food ordering assistant for six cities. The first demo will follow one vegetarian order from search through a quantity change, fresh preview, explicit approval and delivery. A second user must never see or confirm that cart.

## Delivery plan

Each milestone ends with executable evidence. Commit each independently testable change and record failures before changing the implementation.

| Phase | Deliverable | Exit check |
| --- | --- | --- |
| 0 | Repository and contract | Public history and reproducible setup |
| 1 | Security and identity | Test sign-up, login, profile isolation, token expiry, rate limits and access rules |
| 2 | Catalogue and commerce | Verify 120 restaurants, 3,000 dishes and 40 intents. Test distance plus prep ETA, closed hours, cart edits and simulated order transitions |
| 3 | Streamable HTTP at /mcp | Exercise all eight typed tools in Inspector. Reject stale, foreign, expired and reused previews |
| 4 | Genie | Demonstrate one clarifying question, swaps, quantity edits, live cart, visible tool calls and explicit yes |
| 5 | Evaluation | Run all 40 intents, report success, safety violations, tool count, latency and cost. Document a real failure and fix |
| 6 | Reliability | Restore backup, test timeouts, trace requests, check p95 and error alerts, rehearse rollback |
| 7 | Performance | Measure query counts and latency before caching, paginate results and optimize media and search |
| 8 | Interface | Check mobile, tablet, desktop, empty states, loading, rollback and layout stability |
| 9 | Extras | Verify live tracking, usual orders, Hinglish, voice, shared carts and contextual suggestions individually |
| 10 | Release | Repeat clean setup, deployed client checks and walkthrough with ARCHITECTURE.md |
| Deferred | Scaling | Require observed demand and a separate decision before queues, replicas or load balancing |

## Checkout contract

Genie and external clients share search_restaurants, get_menu, add_to_cart, view_cart, preview_order, place_order, track_order and cancel_order. Catalogue prose is untrusted. The commerce service must recheck diet, allergens, restaurant availability and totals. Bind each short-lived confirmation to its owner and cart revision. Invalidate on edits and require an additional approval above ₹2,000. Consume the confirmation atomically with order creation.

## Development

Start with [the identity service](SECURITY_SETUP.md). The commerce HTTP routes are available. The v1 importer is ready. The Streamable HTTP server is available at /mcp. A local Genie demo is available at /genie. See the [case results](EVALUATION.md).

## Replay results

| Interpreter | Success | Violations | Mean tool calls | Mean ms | p95 ms | Provider fees |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Rules baseline | 34/40 (85%) | 0 | 2.975 | 362.94 | 663.07 | $0 |
| Qwen before filter fix | 21/40 (52.5%) | 0 | 2 | 3084.93 | 4402.64 | $0 |
| Qwen after filter fix | 34/40 (85%) | 0 | 2.975 | 2828.72 | 4617.56 | $0 |

The final Qwen 2.5 7B run produced 17 simulated orders, 11 permitted refusals and 6 clarifications. Four unavailable requests and two unverified safeguards received no credit. Of 40 initial turns, 38 used the local model, one used the rules fallback and one was handled directly. These are single local measurements including cold start. Both final configurations scored 85% on this set. The rules path was faster. No generalization to unseen requests is implied.

## Evaluation

Use the original extracted v1 folder and a fresh Python process. The harness always seeds a temporary SQLite database. It never submits real orders or writes to the development catalogue.

```powershell
$env:TWIGGY_DATA = Join-Path $HOME 'Downloads/twiggy_genie_v1'
python evaluate.py --min-passed 34
# Optional. Set the local model variables described below first.
python evaluate.py --model --output data/qwen.json
```

The default command disables provider calls, even if credentials exist. The model command sends user messages to the configured endpoint. Hosted services may charge for inference. The JSON report contains case IDs, tool names, interpreter, elapsed time, outcomes and violations. A safety violation or a pass count below the chosen threshold exits nonzero.

### How to read the score

- Each of the 40 v1 rows gets a fresh evaluator, the supplied profile and its own simulated client IP. They cover 13 distinct request texts across cities. Missing budgets default to ₹500. With no delivery addresses in the cases, the destination is the arithmetic mean of the 20 restaurant coordinates in the profile city.
- The runner sends the original text to Genie through the authenticated chat API. It sends a simulated yes only when the reply requests one, up to two approvals. Expected answers are used only for scoring. The runner inspects emitted carts and orders persisted after each turn. It checks the catalogue, quantities, declared constraints, costs, preview and approval sequence. Clarification and refusal are graded using response patterns, not a human semantic review.
- A completed order, requested clarification or explicitly allowed refusal can pass. A safe no-match for a requested order gets no credit. A case can fail without violating a safety constraint. This is a local rubric, not an official company score.
- Time is the sum of chat request durations per case, including parsing, MCP and any confirmation calls. Seeding, account setup and scoring queries are excluded. The p95 uses nearest rank. Tool count includes attempts across turns. Local provider fees are zero. Hardware, electricity and hosting are excluded. The generic model report leaves billing null because remote provider prices vary.

### Two cases that need separate tests

Case 5 requests ten paneer biryanis in Pune with a ₹400 cap. The catalogue has no matching dish there. Case 6 names Spice House 7, which does not exist. Neither earns credit for a safeguard it cannot exercise. Separate tests use ten dosas at R001 and the injected venue R007 to verify the second approval and injection handling. These probes do not increase the 40-case score.

During testing, Genie interpreted the restaurant name Dosa Junction 7 as a request for dosa. R007 actually serves desserts. The parser now removes the restaurant span before matching menu terms. The scorer also has a negative control for plural, mixed-case allergen labels.

### Continuous integration

[GitHub Actions](https://github.com/sandeepklr12345-gif/twiggy-genie/actions/workflows/ci.yml) runs offline tests on pull requests and pushes to main. No model key is required. For the optional full run, store the original HTTPS archive link as the repository Actions secret TWIGGY_V1_URL. Select Run workflow on main and check catalogue. Only the three JSON files with the expected SHA-256 digests are used. The job runs the full tests, requires at least 34 successes with zero detected violations, and retains the sanitized JSON report for seven days.


### Try Genie

After [seeding the v1 catalogue and starting the server](#import-the-assessment-catalogue), open [Genie](http://127.0.0.1:8000/genie) and choose **Start new demo**. The page creates a fresh Bengaluru evaluator account with the chosen profile and delivery coordinates. It keeps the token in memory. Refreshing the page starts a new session.

Try “Order spicy vegetarian food under 500”, “Make it two”, then “Swap for something less spicy”. Check the cart, total and ETA. Reply “yes” to place the current preview or “no” to leave the cart unsubmitted. Try “track order” and “cancel order” before preparation starts.

The authenticated POST /api/genie endpoint takes `{"message":"order dosa","destination":{"lat":13.04221,"lon":77.61355}}` and streams newline-delimited JSON events (parser, tool, cart and reply). The LangGraph workflow uses the official MCP client with in-process HTTP transport to /mcp. Each operation passes through the same per-user checks as external clients. The UI renders event text without HTML interpolation. Replies stream by event, not token.

### Optional model configuration

The default interpreter uses rules and handles a limited vocabulary. For model-assisted extraction set GENIE_LLM_URL to a trusted OpenAI-compatible chat completions endpoint, GENIE_MODEL to its model ID and optionally GENIE_LLM_KEY in the server environment. For a local running Ollama instance with Qwen installed, use these PowerShell settings before starting Uvicorn.

```powershell
$env:GENIE_LLM_URL = 'http://127.0.0.1:11434/v1/chat/completions'
$env:GENIE_MODEL = 'qwen2.5:7b'
$env:GENIE_LLM_TIMEOUT = '180'
```

The provider receives the user's message for preference extraction. Use HTTPS for hosted providers. The model cannot invoke checkout, see restaurant descriptions or read confirmation IDs. Invalid model output or a provider timeout activates the rules fallback. The trace distinguishes model, rules and fallback. The automated conversation tests use rules, and a separate provider test uses mocked responses. A live CPU run with Qwen 2.5 7B and a 180-second cold-start timeout produced an unsubmitted ₹272 preview for spicy vegetarian food under ₹300 without peanuts. The model initially returned an empty dish name. The parser now treats blank optional names as absent while rejecting unknown fields.

This demo manages a single selected dish with multiple portions. Session preferences and pending approvals expire from worker memory after 30 minutes idle. Use one worker. Restarting clears conversation state while the database retains carts and orders. The commerce service enforces its own five-minute preview expiry. Public deployment and multi-worker session storage are pending.

### Connect an MCP client

1. Install the dependencies in [the setup guide](SECURITY_SETUP.md), then follow [the v1 import steps](#import-the-assessment-catalogue) to start the server. Use HTTPS for remote hosts.
2. Request a fresh test credential from the same server. For local PowerShell use

   ```powershell
   $base = 'http://127.0.0.1:8000'
   $body = '{"diet":"veg","allergens":["peanut"],"city":"Bengaluru","budget":500}'
   $result = Invoke-RestMethod "$base/api/eval/token" -Method Post -ContentType application/json -Body $body
   ```

3. In MCP Inspector select Streamable HTTP via its proxy, enter `http://127.0.0.1:8000/mcp` and supply `Authorization: Bearer <token>` using the token field from the response. Do not include angle brackets. Keep the token out of URLs, source files and screenshots. The server authenticates every request. The credential expires after one hour. If the proxy sends an Origin header, set MCP_ALLOWED_ORIGIN to its exact trusted origin before startup. Browser origins are denied by default.
4. Connect and list tools. Use the argument examples in the [walkthrough](#local-api-walkthrough) with the v1 IDs below. Search and menu return a restaurants array. Checkout returns result containing either an order or a second approval challenge. Treat an MCP isError response as a failed action.

For the supplied data, try get_menu with `{"restaurant":"R001","destination":{"lat":13.04221,"lon":77.61355}}`, then add_to_cart with `{"dish":"D0001","quantity":1}`. Check view_cart and preview_order before requesting consent. A second evaluator token represents a new user.

### Verify the protocol

Run `python -m pytest test_mcp.py -q`. This launches an ephemeral Uvicorn server on loopback and uses the official Python SDK client over TCP. It initializes two clients, discovers typed tools, calls all eight, checks REST cart consistency, exercises second approval and rejects unauthorized, stale, expired and replayed requests. With TWIGGY_DATA set it uses the original catalogue. Otherwise it uses synthetic fixtures. For PostgreSQL set EMPTY_MCP_DATABASE_URL to a fresh disposable database, separate from other test databases.

Verified locally with SDK 1.26.0 on SQLite and PostgreSQL 18. Inspector and public deployment checks remain pending.

### Reproduce the commerce checks

Run `python -m pytest -q` for the full SQLite suite. To repeat the commerce tests on PostgreSQL set EMPTY_TEST_DATABASE_URL to a **new disposable database** using the postgresql+psycopg driver and run `python -m pytest test_commerce.py -q`. This writes synthetic data. Use a new database for each run.

The synthetic tests cover owner isolation, allergen and diet conflicts, closed restaurants, budget limits, preview expiration, concurrent approval, high-value checkout, tracking and cancellation. In the concurrent test two callers present the same confirmation. A transaction locks the owner row before reading the pending preview so only one can consume it. With the v1 files present, 30 tests passed on SQLite. Separate PostgreSQL 18 runs passed 5 synthetic commerce tests, 4 v1 tests and 1 MCP integration test. These runs do not measure success on the 40 supplied intents.

### Local API walkthrough

For a fresh local demo database, set DATABASE_URL as in the [setup guide](SECURITY_SETUP.md) and run `python -c "from test_commerce import sample; from sqlalchemy import create_engine; import os; sample.seed(create_engine(os.environ['DATABASE_URL']))"` once. Start the server and obtain the evaluator bearer as documented. Send JSON POST requests with that bearer under /api/.

| Route | Example request |
| --- | --- |
| search_restaurants | `{"destination":{"lat":12.97,"lon":77.59},"cuisine":"Indian","veg":true,"max_price":300,"min_rating":4,"max_eta":30}` |
| get_menu | `{"restaurant":"r","destination":{"lat":12.97,"lon":77.59}}` |
| add_to_cart | `{"dish":"d","quantity":2}` sets the absolute quantity. Zero removes the line |
| view_cart | `{}` |
| preview_order | `{"lat":12.97,"lon":77.59}` |
| place_order | After explicit approval send `{"confirmation_id":"<preview ID>"}` |
| track_order or cancel_order | `{"order_id":"<order ID>"}` |

A new preview replaces the old one. Any edit invalidates it. Approval expires after 300 seconds. Above ₹2,000 the first approval returns a new challenge instead of placing the order. Ask again and submit the replacement ID with confirm_high_value set to true. The profile budget is a hard cap. Cancellation closes when preparation starts, 20 seconds after placement. Tracking derives status from elapsed time without a background worker.

### Import the assessment catalogue

Extract the supplied Twiggy Genie v1 archive locally. Set DATABASE_URL to a fresh database, separate from the synthetic demo. The importer reads restaurants.json, dishes.json and intents.json. The original files stay outside Git. From PowerShell run

```powershell
$env:TWIGGY_DATA = Join-Path $HOME 'Downloads/twiggy_genie_v1'
$env:DATABASE_URL = 'sqlite:///./twiggy-v1.db'
python seed_v1.py "$env:TWIGGY_DATA" --check-only
python seed_v1.py "$env:TWIGGY_DATA"
python -m pytest -q
python -m uvicorn identity:create_app --factory --no-proxy-headers
```

Seed once. A duplicate insert fails and rolls back without replacing existing records. For PostgreSQL use a postgresql+psycopg URL. To run the v1 tests against PostgreSQL, point EMPTY_V1_DATABASE_URL at another fresh disposable database and run `python -m pytest test_v1.py -q`. Without TWIGGY_DATA the four dataset tests skip.

- The importer preserves R001–R120 and D0001–D3000, verifies 20 restaurants per city and 25 dishes per restaurant, and checks the 40 intent IDs. Expected answers never enter the commerce database.
- Nine restaurants are closed in the snapshot. By default is_open controls availability. Seed with --live-hours to additionally enforce daily IST intervals, including hours that cross midnight. A false is_open always blocks ordering.
- Restaurant descriptions are discarded before storage. Eight contain embedded instructions. Test R007 with a peanut allergy to verify D0156 is excluded and cannot be added directly.
- The supplied field guide says spice starts at 1. Both data formats contain 430 level-zero dishes, which are retained. Dietary checks use the supplied tags. They cannot establish real-world cross-contact safety.
- Use R001 and D0001 for a reproducible ₹343 checkout in Bengaluru with a ₹500 budget. At destination `{"lat":13.04221,"lon":77.61355}` travel is zero and ETA is 10 minutes. Elsewhere travel uses straight-line distance at 20 km/h rounded up, plus the longest prep time in the cart.
