# 07 · Performance plan

**Planned.** The current search joins restaurants and dishes, then applies several filters in Python. Returning every eligible dish can make the MCP response large. Measure query count, rows scanned, response bytes and p95 separately for search, menu and chat before changing behavior.

1. Push safe filters into the database. Check the set of returned IDs against the v1 tests for all cities.
2. Add stable cursor pagination and update Genie to consider subsequent pages before claiming it found the fastest match. Verify no skipped or duplicated IDs.
3. Evaluate a catalogue cache only against a measured bottleneck. A cache must not share personalized results across users or bypass live checkout checks. Define expiry and invalidation on catalogue changes.
4. Configure Brotli where supported, excluding event streams. Debounce rapid searches, reserve image dimensions and use responsive WebP when photos exist.

Release evidence should include a reproducible before/after table, the original safety suite and a replay with no new constraint violations.
