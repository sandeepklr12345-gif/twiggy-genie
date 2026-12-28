# Twiggy Genie

[![Twiggy checks](https://github.com/sandeepklr12345-gif/twiggy-genie/actions/workflows/ci.yml/badge.svg)](https://github.com/sandeepklr12345-gif/twiggy-genie/actions/workflows/ci.yml)

Order from a six-city food catalogue through Genie chat or an MCP client. Both use the same commerce service to enforce dietary preferences, allergens, budget and checkout approval. Orders and delivery are simulated.

<img src="https://raw.githubusercontent.com/sandeepklr12345-gif/sandeepklr12345-gif/58e17ee3f0b63732ab9feb02069dbad16c84ff58/metro/routes/market.svg" width="100%" alt="" />

[Architecture](ARCHITECTURE.md) · [Phase guide](docs/README.md) · [Evaluation results](EVALUATION.md) · [Operations](docs/06-reliability.md)

**Live demo** · [Open Genie](https://twiggy-genie-j19y.onrender.com/) · [Check readiness](https://twiggy-genie-j19y.onrender.com/readyz)

For the hosted demo use `https://twiggy-genie-j19y.onrender.com` as the base in the token example below. Connect a Streamable HTTP client to `https://twiggy-genie-j19y.onrender.com/mcp` with that bearer. The free host can take a minute to wake up. Genie uses rules by default. Optional deployments can configure `GENIE_LLM_URL` for model extraction and `MCP_ALLOWED_ORIGIN` for a trusted browser Inspector origin.

## Repository map

| Path | Responsibility |
| --- | --- |
| [twiggy/](twiggy/) | FastAPI factory, identity, catalogue, commerce, MCP and telemetry |
| [twiggy/agent/](twiggy/agent/) | Preference extraction and LangGraph conversation flow |
| [twiggy/web/](twiggy/web/) | Genie browser interface |
| [rust/commerce-core/](rust/commerce-core/) | Native catalogue filtering through PyO3 |
| [scripts/](scripts/) | Dataset import, evaluations and encrypted recovery |
| [tests/](tests/) | Synthetic fixtures, protocol checks and integration tests |
| [ops/](ops/) | Release controller, timers, monitoring and alerts |
| [docs/](docs/) | Phase guides and walkthrough |
| [.github/workflows/](.github/workflows/) | Continuous integration |

Run all commands from the repository root. The refactor keeps the same database and HTTP routes. Use the module commands below when updating an existing checkout.

## Quick start

Use Python 3.11 with SQLite serialization support, a stable Rust toolchain and the extracted assessment folder containing restaurants.json, dishes.json and intents.json. Run these PowerShell commands from the repository root. The archive and credentials are intentionally excluded from Git.

```powershell
python -m venv .venv
$python = ".\.venv\Scripts\python.exe"
& $python -m pip install -r requirements.txt
$env:TWIGGY_DATA = Join-Path $HOME 'Downloads/twiggy_genie_v1'
$env:DATABASE_URL = 'sqlite:///./twiggy-v1.db'
& $python -m scripts.seed_v1 "$env:TWIGGY_DATA" --check-only
# Run the next line only for an empty catalogue
& $python -m scripts.seed_v1 "$env:TWIGGY_DATA"
& $python -m uvicorn twiggy.identity:create_app --factory --no-proxy-headers --no-access-log
```

On later starts set DATABASE_URL and run the Uvicorn command without reseeding. PostgreSQL also works with a postgresql+psycopg URL. Use one worker for conversation continuity. [Readiness](http://127.0.0.1:8000/readyz) should return HTTP 200 after seeding.

### Try Genie

Open [Genie](http://127.0.0.1:8000/genie), choose **Start new demo** and try these turns in order.

1. “Order spicy vegetarian food under 500.” Check the recommendation, tool trace and total.
2. “Make it two.” If two portions exceed the budget, Genie asks before proceeding.
3. “Swap for something less spicy.” Check the replacement and new preview.
4. Reply “yes” only if the preview is acceptable. “No” leaves the cart unsubmitted.

Choose Bengaluru, Chennai, Delhi, Hyderabad, Mumbai or Pune in preferences. Starting another demo keeps your selected preferences and creates a fresh account with an empty cart. Review the city and coordinates before saving.

Try “recommend something filling under 400” and “choose 1”. Recommendations wait for a choice. You can also type “masala dosa 400 rupaye ke andar bina moongfali”. Voice input, where supported, leaves an editable draft. The live service uses rules. [Optional model configuration](docs/04-genie.md) and [the release guide](docs/11-integration.md) explain the boundaries.

### Get an MCP bearer token

In a second PowerShell terminal request a fresh user from the running server.

```powershell
$base = 'http://127.0.0.1:8000'
$profile = '{"diet":"veg","allergens":["peanut"],"city":"Bengaluru","budget":500}'
$session = Invoke-RestMethod "$base/api/eval/token" -Method Post -ContentType application/json -Body $profile
$headers = @{ Authorization = "Bearer $($session.token)" }
Invoke-RestMethod "$base/api/me" -Headers $headers
```

POST /api/eval/token returns a JSON object with a token field. Set the client's **Streamable HTTP** URL to `http://127.0.0.1:8000/mcp` and pass `Authorization: Bearer <token>` on each request. Tokens expire after one hour. Keep them out of screenshots, logs and repository files. Use HTTPS on a remote host.

| Tool | Example input |
| --- | --- |
| search_restaurants | `{"destination":{"lat":13.04221,"lon":77.61355},"veg":true,"max_price":500,"max_eta":30}` |
| get_menu | `{"restaurant":"R001","destination":{"lat":13.04221,"lon":77.61355}}` |
| add_to_cart | `{"dish":"D0001","quantity":1}` |
| view_cart | `{}` |
| preview_order | `{"lat":13.04221,"lon":77.61355}` |
| place_order | `{"confirmation_id":"<approved preview ID>"}` |
| track_order | `{"order_id":"<returned order ID>"}` |
| cancel_order | `{"order_id":"<returned order ID>"}` |

For the supplied R001 example expect ₹343 and 10 minutes. Show the preview before submitting. Edits invalidate approval. A preview expires after five minutes. Above ₹2,000 collect a second approval and send the replacement confirmation ID with confirm_high_value set to true. [Client walkthrough](docs/03-mcp.md) · [Session security](SECURITY_SETUP.md)

## Evaluation

Run the local checks with TWIGGY_DATA set. The default evaluation uses a disposable database and never calls a paid provider.

```powershell
& $python -m pytest -q
& $python -m scripts.eval_paths --min-passed 8
& $python -m scripts.evaluate --min-passed 34
```

The separate [live workflow](https://github.com/sandeepklr12345-gif/twiggy-genie/actions/workflows/live.yml) uses MCP Inspector CLI for discovery and the Python SDK for all eight tools. The SDK command below creates two evaluator accounts and places and cancels **one simulated order**. Use it only on a v1 simulation. Add `--expiry` for a five-minute wait and an expired-preview check.

```powershell
& $python -m scripts.smoke_live --base-url https://twiggy-genie-j19y.onrender.com
```

| Local run | Task success | Detected violations | Mean calls | Mean latency | p95 latency | Provider fees |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 1.1.0 rules | 34/40 | 0 | 2.975 | 983.25 ms | 1691.72 ms | $0 |
| Integration baseline | 34/40 | 0 | 2.975 | 427.32 ms | 786.12 ms | $0 |
| [Phase 10C rules replay](docs/10-release.md) | 34/40 | 0 | 2.975 | 398 ms | 728 ms | $0 |
| Phase 5 Qwen before filter fix | 21/40 | 0 | 2.000 | 3,085 ms | 4,403 ms | $0 |
| Phase 5 Qwen after filter fix | 34/40 | 0 | 2.975 | 2,829 ms | 4,618 ms | $0 |

The 40 supplied rows contain 13 distinct requests. The corrected Qwen run used model output on 38 initial turns, fallback on one and direct clarification on one. The 34 successes were 17 simulated orders, 11 permitted refusals and 6 clarifications. Four unavailable meals and two cases that could not exercise the intended safeguard received no credit. Local provider fees exclude hardware and electricity.

The model initially treated “Jain” as a cuisine and eliminated all restaurants. Grounding the filters in the user's words and keeping dietary requirements separate recovered those matches. [Methods, limitations and CI](docs/05-evaluation.md) · [All 40 cases](EVALUATION.md)

## Verification and operations

The integration run passed 133 local tests with the supplied files and disposable PostgreSQL databases. The [24 conversational regressions](tests/test_conversations.py) and eight existing paths are separate from the 40 scored cases. Qwen rows above are historical. No hosted model was used for this release. See [release checks and rollback](docs/11-integration.md).

| Need | Where to look |
| --- | --- |
| Sign up, log in or inspect access rules | [Identity](docs/01-security.md) |
| Seed, query or edit a cart | [Commerce](docs/02-commerce.md) |
| Understand preview expiry and duplicate prevention | [Checkout design](ARCHITECTURE.md#why-confirmation-lives-in-code) |
| Trace a slow request or restore a snapshot | [Reliability runbook](docs/06-reliability.md) |
| Check hosting and walkthrough readiness | [Release checklist](docs/10-release.md) |

Chat supports several dishes from one restaurant. Use “add” for another item and the quantity buttons for individual lines. Conversation state persists for the same credential across restarts, with a 30-minute idle limit. Delivery is simulated and dietary checks rely on supplied labels. Production scheduling and alert forwarding require host configuration.
