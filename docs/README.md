# Phase guide

[Project home](../README.md) · [Architecture](../ARCHITECTURE.md) · [Case results](../EVALUATION.md)

| Phase | Read for | Status |
| --- | --- | --- |
| [00 · Assessment contract](00-foundation.md) | Repository and assessment requirements | Implemented locally |
| [01 · Identity and authorization](01-security.md) | Access rules and isolation tests | Implemented locally |
| [02 · Catalogue and commerce](02-commerce.md) | Seeding, menus, pricing and order states | Implemented locally |
| [03 · Streamable HTTP](03-mcp.md) | Transport and real-client checks | Implemented locally |
| [04 · Genie conversations](04-genie.md) | Interpreter, tool loop and approvals | Implemented locally |
| [05 · Evaluations and CI](05-evaluation.md) | Scoring, failures and reproduction | Implemented locally |
| [06 · Reliability runbook](06-reliability.md) | Backups, tracing, alerts and deployment recovery | Tested locally, host setup pending |
| [07A · Checkout and request safety](#phase-7a) | Browser policy, account limits and stricter order constraints | Tested locally |
| [07B · Performance plan](07-performance.md) | Baseline, queries and caching | Rust search integrated, further optimization planned |
| [08 · Interface](08-interface.md) | Responsive interaction checks | Four browser widths tested |
| [09 · Optional features](09-extras.md) | History, tracking and speech | Speech tested with mocks |
| [10 · Release and walkthrough](10-release.md) | Initial hosting and interview demo | Historical results |
| [11–15 and 17 · Integration](11-integration.md) | Agent planning, release evidence, external checks and rollback | 1.1.0 |

Scaling remains a separate decision after measuring demand. The current deployment model assumes one worker. No shared session service, load balancer or background work queue is required for the local demo.

## Revised assessment plan

Protect the 20-point MCP contract, 20-point agent workflow and 15-point guardrails first. Keep the existing commerce, identity, evaluation and engineering checks running on every change. A local pass does not establish that the public link works. Run a public smoke test before optional work and repeat it at release.

### Prompt selection

Of 108 production-readiness prompts, 46 apply to this assessment. The table uses the original numbering **within each part**. Existing coverage includes partial implementations and host configuration that still needs verification. It does not certify production readiness.

| Part | Keep and verify (20) | Add or strengthen (26) | Outside this scope (62) |
| --- | --- | --- | ---: |
| 1 | 6, 14–19, 26–32 | 5, 7, 8, 10–12 | 12 |
| 2 | 4, 15 | 2, 6, 7, 12 | 10 |
| 3 | 4, 6, 14 | 5, 7–10, 12, 13, 18, 25, 28, 30 | 16 |
| 4 | 7 | 13, 23, 26, 28, 30 | 24 |

Defer infrastructure such as Redis, replicas and worker queues until measurements justify them. There is no current upload, webhook, payment or photo workflow to secure or optimize. Never apply optimistic UI to order placement. The commerce transaction remains authoritative.

### Phase 7A

Part 3 prompts 12 and 13 and Part 4 prompt 13 extend existing validation and integration tests.

- Cookie-authenticated writes check browser origin and fetch metadata. Duplicate authorization headers are rejected. Genie gets a fresh CSP nonce per page and HTTPS responses carry HSTS. TLS termination and redirects remain deployment tasks.
- A fixed window allows 90 authenticated operations per owner per minute, in addition to the existing peer limits. Internal MCP requests count. Logout is exempt from the owner quota only. Counters are per process.
- Submit separate allergen strings. Empty, oversized and delimiter-packed entries fail validation. The label vocabulary remains limited to catalogue tags and supported aliases.
- A client can send optional limits to preview_order. For example, use `{"lat":13.04221,"lon":77.61355,"limits":{"max_total":300,"max_eta":30,"veg":true,"avoid":["peanut"]}}`. Genie supplies the active constraints. They can only narrow the saved profile. The server persists them with the preview, rechecks them before placement and keeps them through a second approval.
- Regression example: select ₹150 rice, lower the chat budget to ₹100 and ask for a preview. Genie must refuse to issue approval for the old cart. A subsequent yes cannot place it.

**Local evidence** — 40 automated tests passed with the supplied catalogue and disposable PostgreSQL restore drill. The separate rules replay passed 34/40 cases with zero detected violations and 2.975 mean calls. Mean time was 415.5 ms per case and p95 was 687.59 ms. No provider fees. The model was not rerun for this checkpoint. See [guardrail tests](../tests/test_guardrails.py) and [scoring rules](05-evaluation.md).

### Remaining milestones

| Stage | Prompt references | Acceptance check |
| --- | --- | --- |
| 7B · Performance | P1 5, 7 · P2 2 · P3 30 | Benchmark full requests. Check query plans before adding indexes. Preserve eligible IDs and fastest match across pages. Exclude streams from compression. |
| 8 · Interface | P1 8, 10–12 · P2 6–7 · P3 5, 7–10 · P4 23, 26, 28, 30 | Test mobile and desktop, keyboard use, contrast, reduced motion, clear errors, loading and empty states. Format prices for India. Avoid blind checkout retries. |
| 9 · Optional features | Assessment bonus criteria | Prioritize live tracking, then language or voice support. Only demonstrate features verified on the live URL. |
| 10 · Release | P2 12 · P3 18, 25, 28 | Audit dependencies, verify HTTPS and shutdown, exercise alert delivery, then test two users and all eight tools on the public endpoint. Rehearse the walkthrough. |

For every milestone, keep the same 40 inputs and scorer. Investigate any new violation or drop below 34 successes. Record separate model and rules results when both are run. No local metric guarantees an organizer score.
