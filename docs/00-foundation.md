# 00 · Assessment contract

The vertical slice begins with a fresh evaluator and ends at a persisted, simulated order. No real payment or delivery system is connected. The same owner and checkout checks apply to chat and direct MCP calls.

| Requirement | Evidence |
| --- | --- |
| M1 · Identity | [Access model](01-security.md) and [identity tests](../tests/test_identity.py) |
| M2 · Commerce | [Import and HTTP examples](02-commerce.md) |
| M3 · Remote protocol | [Client exercise](03-mcp.md) and [HTTP tests](../tests/test_mcp.py) |
| M4 · Genie | [Conversation design](04-genie.md) |
| M5 · Guardrails | [Checkout boundary](../ARCHITECTURE.md) and [adversarial cases](../tests/test_eval.py) |
| M6 · Evaluation | [Reproduction guide](05-evaluation.md) and [case ledger](../EVALUATION.md) |

## Development practice

Use a fresh virtual environment and separate disposable databases for tests. Keep the source archive outside Git. Commit changes with their regression tests. Inspect failures in the first affected layer before changing the prompts. The [release checklist](10-release.md) separates local checks from evidence on the submitted host.
