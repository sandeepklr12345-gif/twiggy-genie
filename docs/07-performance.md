# 07 · Catalogue performance

## Local results

A Bengaluru vegetarian search with a peanut exclusion and ₹500 budget returned the same 50,057 decoded bytes. SQLAlchemy now passes 450 candidate rows to Python, down from 3,000. The city has 18 active restaurants with 25 dishes each. This measures rows transferred, not physical reads. Search used two SQL statements including authentication in both versions. There was no per-restaurant query to batch.

| Request | Concurrent clients | Median ms before → after | p95 ms before → after | Requests/s before → after |
| --- | ---: | ---: | ---: | ---: |
| Search | 1 | 84.26 → 19.31 | 265.53 → 23.78 | 8.85 → 38.54 |
| Search | 4 | 734.16 → 90.28 | 832.46 → 112.81 | 5.17 → 40.36 |
| Search | 8 | 1699.91 → 185.22 | 2022.26 → 220.62 | 4.31 → 36.90 |
| R001 menu | 1 | 10.91 → 9.22 | 12.37 → 11.64 | 94.65 → 105.81 |

Brotli reduced search body size to 5,274 bytes and the menu from 2,939 to 492 bytes. REST catalogue responses use quality 3 only when the client accepts br, the body is at least 1 KiB and compression saves bytes. Chat, MCP streams and authentication responses bypass this path.

## Reproduce

Install requirements with stable Rust available. Set TWIGGY_DATA to the supplied v1 dataset directory. Use SQLite 3.38+ for the JSON operator or PostgreSQL for the service.

```sh
python -m scripts.benchmark
python -m pytest -q
python -X utf8 -m scripts.evaluate --min-passed 34 --output data/perf7.json
```

For the baseline, copy scripts/benchmark.py from 708fc1d into a separate checkout of 0369e2f and run the same benchmark. Measurements used a temporary SQLite database, in-process ASGI, a warm-up and 24 requests per load point on Windows. Network latency and production PostgreSQL capacity remain unmeasured. Throughput flattened between four and eight clients. Repeat on the target host before sizing infrastructure.

The separate 11-run filter comparison over 3,000 v1 rows measured medians of 27.07 ms in Python and 3.06 ms in Rust with equal results. It includes conversion costs and excludes database access. Both HTTP versions already used Rust.

## Behaviour and trade-offs

- Startup creates ix_venue_city_id and ix_menu_venue_id. SQLite used both indexes and still sorted the result. SQL narrows by city and active status before Rust applies eligibility checks. Live availability and checkout rules remain in force.
- Search and menu accept page_size from 1 to 500 eligible dishes, default 500. A restaurant can span pages. Keep filters and credentials fixed and pass the returned cursor as cursor until absent. REST keeps the list body and returns X-Next-Cursor. MCP uses next_cursor. Merge menus by restaurant ID.
- The cursor records the last restaurant and dish IDs with a user and filter fingerprint. It grants no access. Every page reruns authorization and eligibility checks. Changes to opening hours or catalogue data between requests can change results. Genie checks subsequent pages before ranking.
- Personalized caching would require invalidation on profile, stock and availability changes. Revisit if indexed reads become a measured bottleneck. The current interface submits explicit searches and has no catalogue photos to optimize.

## Verification

43 tests passed with the local PostgreSQL setup, including cross-city parity, cursor isolation, later-page ranking and compression checks. Six focused tests also passed on SQLite. The 40-intent replay matched the prior 34 successes with zero detected constraint violations. Case 5 left the high-value flow unverified, case 6 left the venue unverified and cases 15, 20, 29 and 34 found no match. These remain failures.

The replay averaged 2.975 tool calls and 524.92 ms per case with p95 of 953.01 ms. It used 39 rules cases and one direct case with $0 provider cost. These are whole-case measurements, not isolated chat endpoint timings.
