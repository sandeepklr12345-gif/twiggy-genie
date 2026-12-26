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

Start with [the identity service](SECURITY_SETUP.md). The ordering demo and measured evaluation results are pending.
