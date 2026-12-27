# 07 · Performance plan

**Current implementation.** Search still reads joined catalogue rows through SQLAlchemy. It sends those candidate rows to a compiled Rust extension for dietary, allergen, availability, price, cuisine, ETA and distance filtering; authentication, database access and checkout remain in Python. The extension is built as part of `pip install -r requirements.txt`, which requires a stable Rust toolchain. This change has not yet established a production speedup.

An 11-run local microbenchmark on 3,000 synthetic rows measured median filter time of 41.95 ms for the previous Python loop and 2.34 ms for the Rust extension, with identical results. This excludes database and HTTP/MCP costs and is not a production end-to-end result. Measure the complete search path, including Python object access and result materialization, query count, rows scanned, response bytes and p95 separately for search, menu and chat before deciding whether to keep or change this boundary.

1. Compare the Rust implementation against the previous Python filter with representative catalogues, including extension-boundary costs.
2. Push safe filters into the database if profiling shows row transfer or JSON conversion dominates. Check returned IDs against the v1 tests for all cities.
3. Add stable cursor pagination and update Genie to consider subsequent pages before claiming it found the fastest match. Verify no skipped or duplicated IDs.
4. Evaluate a catalogue cache only against a measured bottleneck. A cache must not share personalized results across users or bypass live checkout checks. Define expiry and invalidation on catalogue changes.
5. Configure Brotli where supported, excluding event streams. Debounce rapid searches, reserve image dimensions and use responsive WebP when photos exist.

Release evidence should include a reproducible before/after table, the original safety suite and a replay with no new constraint violations.
