# How Twiggy turns a request into an order

Twiggy runs as one Python service. A shared transaction boundary keeps REST clients, external assistants and Genie subject to the same price, ownership and safety rules. The optional model extracts preferences. Only the commerce handler can commit an order.

## Request paths

```mermaid
flowchart TD
    UI[Genie browser] --> Chat[Authenticated chat API]
    Chat --> Graph[LangGraph turn]
    Graph -->|Preference extraction| Model[Optional model]
    Graph -->|In-process HTTP| MCP[Streamable HTTP MCP]
    Client[External MCP client] -->|Bearer| MCP
    MCP --> Guard[Typed tool adapter]
    Guard --> Core[Commerce handlers]
    REST[Authenticated REST] --> Core
    Core --> DB[(SQLite or PostgreSQL)]
    Files[Validated v1 files] --> Seed[Allowlisted import]
    Seed --> DB
```

The [application factory](twiggy/identity.py) installs request logging and tracing around authentication, rate limiting and endpoint authorization. Both HTTP paths resolve their own principal. Genie forwards the caller's bearer to the official MCP client through an in-process HTTP transport. It never builds a destination from the incoming Host header. External clients use /mcp over the network. Both transports reach [the same typed adapter](twiggy/mcp_tools.py).

## How Genie decides

1. [Genie](twiggy/agent/genie.py) handles direct commands such as tracking, declining or approving before it considers model inference. “Make it two” needs a selected dish. “Something nice” gets a single clarifying question.
2. [Preference extraction](twiggy/agent/intent.py) parses a structured model response when configured and applies deterministic rules. Unsupported response fields trigger fallback. Venue names are separated from food terms. Jain and vegetarian remain dietary constraints.
3. [Turn resolution](twiggy/agent/context.py) distinguishes a new meal from edits, swaps and additions. It retains dietary exclusions, asks about ambiguous references and invalidates old approval on intervening messages. “One more” reads the current quantity from the cart. Selection uses at most 13 search pages and each tool call has a 15-second deadline.
4. [Retrieval](twiggy/agent/rag.py) requires every meaningful term to match an eligible dish. [Ranking](twiggy/agent/planning.py) prefers an explicit goal, then ETA, price and ID. Broad recommendation requests can use [IST meal timing and optional city weather](twiggy/agent/recommend.py). The user must select an option before it can enter the cart. An atomic replacement retains the original item if validation fails.
5. The chat API emits parser, tool, cart and reply events as newline-delimited JSON. [The page](twiggy/web/genie.html) uses text nodes for messages. Confirmation credentials stay on the server for Genie. External MCP clients receive their own preview ID.

The graph is limited to ten steps. A model may propose a schema-validated preference or meal goal. Code handles numbers and confirmation. A credential digest keys the existing chat row, which stores the owner and isolated approval metadata. Old untagged rows retain preferences but require a new preview. No new database table or migration is required. See the [release guide](docs/11-integration.md).

## Why confirmation lives in code

```mermaid
flowchart TD
    Edit[Cart edit] --> Preview[Create five-minute preview]
    Preview --> Consent{User approves?}
    Consent -->|No| Stop[Keep cart]
    Consent -->|Yes| Check{Current owner and quote valid?}
    Check -->|No| Retry[Request fresh preview]
    Check -->|Yes| High{Above ₹2000?}
    High -->|No| Write[Commit order and clear cart]
    High -->|Yes| Rotate[Replace confirmation ID]
    Rotate --> Second{Second approval?}
    Second -->|No| Stop
    Second -->|Yes| Verify[Revalidate and consume challenge]
    Verify -->|Valid| Write
    Verify -->|Invalid| Retry
```

[Checkout](twiggy/commerce.py) stores a pending quote on the owner's cart. A new preview replaces it. A cart edit clears it. Placement takes a write lock through an update of the owner row, checks the pending ID and expiry, then recomputes the quote from the database. The full summary includes the destination, food lines, prices, ETA and total. The profile budget remains a hard ceiling even after approval.

Above ₹2,000 the first approval rotates the ID and returns a challenge. The caller must explicitly pass the replacement ID and confirm_high_value. Order insertion and clearing the pending cart share one transaction. Concurrent attempts serialize and the later one finds no usable preview. This prevents duplicate placement for one preview. It does not tell a caller who lost a response whether the first attempt succeeded.

The application can verify possession of a current confirmation. An external assistant is responsible for collecting human consent. Genie gates placement on its own explicit affirmative turn. No model instruction can bypass the commerce checks.

The [Rust search core](rust/commerce-core/src/lib.rs) filters catalogue rows supplied by Python. The commerce layer rechecks eligibility before checkout. Build the native module from the root using the dependency installation command in the README.

## Data and lifetime

| State | Scope and lifetime | Consequence |
| --- | --- | --- |
| users and sessions | Persistent profile, role, optional password hash and expiring credential digests | A client cannot select another owner through a tool argument |
| restaurants and dishes | Validated source IDs and normalized data with restaurant foreign keys | Descriptions and expected outcomes never enter ordering storage |
| carts | One row per owner with quantities and optional preview | Edits replace absolute quantities and invalidate consent |
| orders | Owner-scoped snapshot, placement time and cancellation flag | Status is derived from elapsed time when queried |
| chat_states | Per-credential state in PostgreSQL or SQLite, 30-minute idle limit | Restarts preserve context. The active-turn lock is per process, so deploy one worker |
| Rate limits and metrics | Per process | Additional replicas would need a shared policy and measurement plan |

The simulator computes travel from coordinates at 20 km/h and uses the longest preparation time. Snapshot mode trusts the supplied open flag. Optional live hours additionally enforce IST schedules, including overnight windows. Ingredient labels cannot establish cross-contact safety. The demo has no physical delivery or payment processor.

## Failure handling and evidence

Request IDs correlate logs across nested calls. OpenTelemetry spans cover chat, MCP and commerce. Prometheus histograms include response streaming. Error rates, readiness, deadlines, backup commands and rollback limitations are documented in the [operations runbook](docs/06-reliability.md).

| Decision | Reproduce |
| --- | --- |
| Reject stale or concurrent placement | [Transaction tests](tests/test_commerce.py) |
| Require an independent second approval | [Authenticated wire test](tests/test_mcp.py) |
| Keep user input out of request logs | [Telemetry tests](tests/test_observability.py) |
| Recover persisted state | [Restore drills](tests/test_recovery.py) |
| Diagnose an agent failure | [Evaluation report](EVALUATION.md) |
| Verify public behavior | [Release checklist](docs/10-release.md) |
