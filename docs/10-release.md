# 10 · Release and walkthrough

## 10A · Handling unavailable requests

The [catalogue regression test](../tests/test_alternatives.py) checks the supplied v1 data independently of the agent. All six unsuccessful requests lack the specified dish, venue or cuisine in the requested city, even before checking hours.

| Case | Catalogue gap | Choices after “show alternatives” |
| --- | --- | ---: |
| 5 | Pune has no paneer biryani. Ten portions must fit ₹400. | 0 |
| 6 | Bengaluru has no Spice House 7. R007 is Dosa Junction 7. | 3 |
| 15, 29 | Delhi and Pune have no chicken biryani. | 3 each |
| 20 | Mumbai has no restaurant tagged Desserts. | 3 |
| 34 | Hyderabad has no restaurant tagged Desserts. No eligible vegetarian substitute fit ₹150. | 0 |

To repeat the follow-up, use the original profile, request and city-centre destination from the [evaluation](05-evaluation.md). Send “show alternatives” in the same chat and inspect the cart before choosing. All six carts stayed empty. For the four cases with options, “choose 1” produced a fresh preview. Changing a price or sending an intervening message invalidates the original choice. A separate approval is required to order.

These follow-ups receive no credit in the original replay. The unchanged scorer recorded 34/40 successes, zero detected violations, 2.975 calls per case, mean 366.72 ms, p95 669.74 ms and $0 provider fees in one local run. The backend passed 51 tests. Chrome passed four viewport checks including the 360px alternative selection flow. See the [separate safeguard probes](../tests/test_eval.py) for the high-value and injected-venue scenarios.

## 10B · Hosting and regression review

[Genie](https://twiggy-genie-j19y.onrender.com/) runs on a free Render Docker service with a dedicated Neon PostgreSQL database in Singapore. Use [readiness](https://twiggy-genie-j19y.onrender.com/readyz) after a cold start. The existing service deploys manually from main. The [blueprint](../render.yaml) is an alternative for a new installation and uses CI-gated deployments.

Configure DATABASE_URL with a direct Neon endpoint and TWIGGY_V1_URL with the supplied assessment ZIP in the host environment. [Startup](../ops/serve.py) checks the three JSON digests on first import, serializes concurrent seeds, and stops if an existing catalogue has unexpected IDs. Subsequent starts reuse the existing database. The live count check found 120 restaurants and 3,000 dishes across six cities.

The review of 6167d63 caught an error hidden by the aggregate score. Partial matching accepted four substitutions for egg fried rice and a wrong item or quantity in case 15. Requiring all meaningful dish terms restored refusals in 12, 19, 26 and 33 and a no-match in 15. The scoring function stayed unchanged. The revised rules run recorded 34/40, zero detected violations, 2.975 mean calls, 883.79 ms mean, 1,543.72 ms p95 and $0 provider cost. The 64 local tests include eight additional synthetic conversation paths. Those paths do not count toward the 40 supplied cases.

The [smoke script](../scripts/smoke_live.py) creates two simulated accounts and places and cancels one simulated order. It checks the cart against the preview before placement. Use it only against a simulation.

## 10C · Public client verification

The [external check](https://github.com/sandeepklr12345-gif/twiggy-genie/actions/runs/52079150718) ran after Render deployed [95163bf](https://github.com/sandeepklr12345-gif/twiggy-genie/commit/95163bfbf6711bb9ec57584782a66bcb31707dbe). MCP Inspector CLI listed the eight expected tools. The Python SDK exercised them with two fresh accounts over HTTPS. The run rejected anonymous and revoked credentials, a peanut dish, a meat dish, a closed restaurant, an over-budget cart and missing, foreign, stale and replayed approvals. It checked that R007's injected description stayed out of search results.

An earlier deployment reported success while live chat still included “without peanuts and dairy” in the restaurant name. A [container check](../Dockerfile) now verifies the imported parser before the image ships. When Render provides a valid commit hash, [/healthz](https://twiggy-genie-j19y.onrender.com/healthz) includes the first twelve characters. The client test exercises the original failing request against the public URL.

The SDK placed and cancelled a simulated ₹343 order. A ₹2,401 preview triggered a second challenge and never became an order. The run also checked a Hinglish decline, a fresh preview for “wahi dobara” and owner-only access to the cancelled order's SSE snapshot. The [workflow](../.github/workflows/live.yml) runs on main when the smoke script or workflow changes. Run it manually after a deployment to verify the version currently serving traffic.

Local checks passed 67 tests with the v1 data and a PostgreSQL restore drill. The unchanged 40-case scorer recorded 34 successes, zero detected violations, 2.975 mean calls, 397.55 ms mean, 728.18 ms p95 and $0 provider fees. Cases 5, 6, 15, 20, 29 and 34 remain the catalogue gaps listed in 10A. Additional tests cover coordinated exclusions, trailing venue constraints and preserving the existing cart when choosing an add-on alternative. None of these extra checks changes the score.

## Before locking links

- Verify a fresh unauthenticated clone of the public repository, install dependencies and seed the exact v1 archive once into persistent storage.
- Configure HTTPS, one worker, trusted proxy addresses, secret storage and the backup destination. Test an actual restore and failed release before switching traffic.
- From another network, visit /genie and /readyz. Create two distinct evaluator tokens. Open /mcp in a real client, list all eight tools and exercise preview, confirmation, tracking and cancellation.
- Verify that a foreign user, stale preview, direct allergen add and closed restaurant fail. Confirm the extra approval above ₹2,000. Recheck readiness after a cold start.
- Check live links immediately before submission. The supplied FAQ sets the deadline at 27 December 2026, 11:59 PM IST and requires availability through 31 January 2027. Links lock on submission. Confirm current organizer instructions if they change.

## Twenty-minute walkthrough

| Minutes | Demonstration |
| --- | --- |
| 0–3 | Show the user request, streamed tools and cart preview |
| 3–7 | Compare the authenticated MCP path with the REST path in twiggy/commerce.py |
| 7–11 | Edit a cart and demonstrate rejection of a stale confirmation |
| 11–15 | Explain why a vague request gets a question and why catalogue descriptions cannot become commands |
| 15–18 | Show the Jain cuisine failure, corrected parser and 40-case score |
| 18–20 | Trace a request and explain deployment limits and recovery |

Use the live system and real measurements. The local rubric is independent of organizer scoring.
