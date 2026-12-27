# Twiggy Genie 1.1.0

[Code under test](https://github.com/sandeepklr12345-gif/twiggy-genie/commit/cfc120093e3058b7770e852c096f050ae6d286f9) · [Evaluation](../EVALUATION.md) · [Live checks](https://github.com/sandeepklr12345-gif/twiggy-genie/actions/workflows/live.yml)

## Integration decisions

The starting point was public main `fc5c521`. The independent branches forked at `6167d63`, before the release safeguards. Selected changes were ported and tested separately. The short source IDs below identify local source commits, not published branch links.

| Phase | What shipped | Boundary |
| --- | --- | --- |
| 11A and 11B | Adapted `106038f` into the existing provider adapter and LangGraph workflow. A validated preference object includes one optional meal goal. | Rules run by default. Explicit commands bypass inference. A model response has no tool or checkout authority. Session owners have separate extraction cache keys. |
| 11C and 11D | Reused the existing all-term retriever. Integrated `dc19ba1` with the existing chat table. | No separate retrieval branch was present. No second conversation store. Legacy records must re-preview. |
| 11E | No-match reasons use actual search results. A choice is rechecked against dish ID, price, name and restaurant. | Intervening messages discard old choices and approval. Failed requests leave the cart intact. Users must request alternatives. |
| 12A | Adapted `b379205`. Text and reviewed voice transcripts share the same Hinglish parser. | Browser tests simulate speech recognition and playback. A spoken “yes” only fills the input. Users still submit it. |
| 12B | Adapted `eb44679` for broad recommendations. Restaurant and dish eligibility precede IST scoring. | Weather is off by default. A configured provider gets the city only. A missing, stale or mismatched observation adds no boost. |
| 17 | Adapted `7e7bc2b` for all six cities. The UI changes the default coordinates and submits the selected diet, allergens and budget. | Saving starts a fresh evaluator, clears the current chat, cart, tracking and approvals and attempts to revoke the old token. Previous orders remain scoped to their owner. |
| 11F | Original 40 scenarios, eight existing paths and 24 separate regression paths. | Repeated official requests and guardrail probes are reported separately. |
| 13 | Version file, container build and exact-revision readiness check. | No DDL migration. Existing session JSON stores the owner and pending approval separately from preferences. The service remains single-worker. |
| 14 | Adapted `98926d5`. Loopback tests use disposable fixtures. HTTPS tests use the supplied catalogue and fresh accounts. | The local race test queries persisted orders. The remote test counts tool responses and cancels the winning simulation. |
| 15 | Adapted `6bc3f5a`. Strict readiness, restart tests, provider fallback and an isolated backup drill. | No production outage, restore, alert delivery or rollback is induced. Existing alert rules are checked with promtool. |

## Reproduce the release checks

Use the [setup instructions](../README.md#quick-start) and set `TWIGGY_DATA` to the extracted v1 directory. Run these locally with the Python environment activated.

```sh
python -m pytest -q -rs
python -m scripts.eval_paths --min-passed 8
python -m scripts.evaluate --min-passed 34
python -m scripts.verify_protocol
python -m scripts.measure_reliability --iterations 10
```

The protocol command starts a temporary server on loopback. The reliability command uses a temporary database. The [restore test](06-reliability.md) requires empty PostgreSQL databases in `DRILL_SOURCE` and `DRILL_TARGET`. Use a disposable PostgreSQL role that can create databases for the hosting test. `EMPTY_V1_DATABASE_URL` selects a separate empty PostgreSQL database for the catalogue tests. Never use a live database for drills.

For a simulation-only HTTPS deployment, compare the Render deploy commit to the reviewed GitHub SHA. Check that `/healthz` and `/readyz?strict=1` both report the same 12-character prefix. Strict readiness checks the two catalogue counts and MCP mount. Tool discovery and the eight input/output schemas are verified separately by the SDK.

The [live workflow](../.github/workflows/live.yml) waits for the matching revision before it issues tokens. It exercises both accounts, places and cancels one simulated order, waits 303 seconds for a real expiry, checks the unchanged cart and revokes the test credentials. Inspector CLI independently lists the tools. Run this job only against the authorized assessment service.

## Local evidence

With the v1 data and PostgreSQL checks enabled the full local suite finished in 342.65 seconds with 133 passes. The final 24-case subset also passed independently. [Integration CI](https://github.com/sandeepklr12345-gif/twiggy-genie/actions/runs/52111893911) passed 121 tests with 12 environment-dependent skips in its offline job. The recovery job separately checks PostgreSQL, rollback and alert syntax. Those counts overlap.

On a local ten-iteration sample, paired readiness and cart reads averaged 14.04 ms with p95 of 40.58 ms and zero errors. The injected model timeout took 798.62 ms to fall back. Encrypted SQLite recovery took 46.53 ms and preserved a cart, simulated order and catalogue. These timings do not predict Render cold starts or managed database recovery time.

## Rollback

If readiness or the client checks fail, stop promotion. In Render, select the previous healthy deploy from Events and roll back to that image. The previous live commit at integration time was `95163bfbf6711bb9ec57584782a66bcb31707dbe`. Keep the existing database and environment. Recheck health, catalogue counts, discovery and fresh preview with a disposable account. Old conversations may require a new preview. Reconcile main with a reviewed revert before the next deployment. The isolated pointer rollback test does not demonstrate a managed Render rollback.

## Twenty-minute walkthrough

| Minutes | Demonstration |
| --- | --- |
| 0–3 | Show the web app, authenticated Streamable HTTP client and shared commerce transactions. |
| 3–6 | Create a disposable profile. Inspect the eight tool schemas and explain why restaurant descriptions stay out of the decision path. |
| 6–10 | Ask for a recommendation. Choose one dish, change quantity and show the new preview. Explain the difference between an unknown dish and a general preference. |
| 10–14 | Walk through preview creation, owner checks, five-minute expiry, cart edits, one-time consumption and a second challenge above ₹2,000. |
| 14–17 | Explain the real “order sushi under 300” failure. The parser dropped the name and retained only the cap. Now the name must match, and a later “yes” cannot order an unrelated dish. Show the regression test. |
| 17–20 | Show the unmodified score, six misses, local and public test boundaries, revision and rollback plan. |
