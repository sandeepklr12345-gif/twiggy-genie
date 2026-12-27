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
| [07 · Performance plan](07-performance.md) | Baseline, queries and caching | Rust search integrated, further optimization planned |
| [08 · Interface plan](08-interface.md) | Responsive interaction checks | Planned |
| [09 · Optional features](09-extras.md) | Candidate features and acceptance criteria | Planned |
| [10 · Release and walkthrough](10-release.md) | Hosting checks and interview demo | Planned |

Scaling remains a separate decision after measuring demand. The current deployment model assumes one worker. No shared session service, load balancer or background work queue is required for the local demo.
