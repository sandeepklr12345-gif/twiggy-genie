# 06 · Reliability runbook

The repository contains a tested recovery command, API instrumentation and an optional Linux host configuration. The timer, collector, notification receiver and deployment controller require installation on the chosen host. They are not active just because the files are in Git.

## Backup and restore

Use Python 3.11 and the [recovery command](../scripts/recovery.py). For PostgreSQL use a standard postgresql+psycopg URL, a matching major version of pg_dump and pg_restore on PATH and a dedicated database. URL host, port, user, password, sslmode and sslrootcert are supported. Use file-backed SQLite for local drills. In-memory encryption is suitable for this small catalogue.

1. Inject DATABASE_URL, BACKUP_DIR and BACKUP_KEY from the host secret store. BACKUP_KEY must be a Fernet key. Generate it once with Fernet.generate_key() and store it separately from snapshots. A lost key cannot be recovered from the archive. Use an absolute private backup directory outside the release tree.
2. Run `python -m scripts.recovery`. It prints the unique archive filename. A consistent database copy is encrypted before writing to a temporary file and renamed after a successful flush. Replicate encrypted snapshots off host and choose a retention period appropriate for the data. No automated deletion is enabled.
3. To schedule daily at 02:15 UTC on the reference Linux host, install the two [backup units](../ops/), place the three variables in a protected /etc/twiggy/backup.env and enable the timer after a successful manual backup. The service uses the active release described below.
4. For restoration supply the original BACKUP_KEY and set RESTORE_DATABASE_URL to a **different, empty** PostgreSQL database or a new SQLite path. Keep the service offline against the restored copy. Run the command below using the actual archive path.

```sh
python -m scripts.recovery --restore "$ARCHIVE_PATH"
```

Verify restaurant and dish counts, user ownership, totals and order status before switching traffic. Revoke restored sessions and pending approvals before public use. The restore refuses an existing SQLite file or public tables in PostgreSQL. It never drops the source. PostgreSQL restores in one transaction without ownership or ACLs. Reapply least-privilege grants separately.

```sh
systemctl daemon-reload
systemctl start twiggy-backup.service
systemctl enable --now twiggy-backup.timer
systemctl list-timers twiggy-backup.timer
```

[Recovery tests](../tests/test_recovery.py) create a synthetic ₹300 order and check it after decryption and restoration. Set DRILL_SOURCE and DRILL_TARGET only to two disposable PostgreSQL URLs to enable the second engine. Wrong-key and existing-target checks run on both engines.

## Timeouts and uncertain outcomes

| Boundary | Limit |
| --- | --- |
| Browser demo token / chat | 15 s / 240 s |
| API including MCP | 20 s, except chat |
| Chat request | GENIE_LLM_TIMEOUT plus 35 s |
| Model | 45 s default total, at most 5 s connect |
| MCP initialization / single tool | 8 s / 15 s |
| PostgreSQL connect / pool / lock / statement | 5 s / 5 s / 3 s / 10 s |
| OTLP export | 5 s |
| Dump or restore process | 300 s |

A deadline before response headers produces 504. After streaming begins the connection can close. Cancelling an awaiting task does not guarantee that a database worker stopped. Check persisted state before retrying checkout. A consumed confirmation cannot create a second order. There is no real payment service.

## Observe a request

- GET /healthz checks process responsiveness. GET /readyz requires both catalogue tables to contain rows. It returns 503 when empty or unavailable. It does not verify all 3,000 rows or external inference.
- Capture X-Request-ID and find the JSON request record with that ID. Follow trace_id from /api/genie to /mcp and the commerce operation. The logger emits a fixed set of fields and maps unknown URLs to unknown. Disable proxy and Uvicorn access logging of query strings. Do not enable verbose SDK logging for live credentials.
- Set OTEL_EXPORTER_OTLP_ENDPOINT to a trusted gRPC collector to enable batched export. No external trace export occurs by default. Use TLS for remote ingestion. The test uses an in-memory exporter.
- Set METRICS_TOKEN to a separate random secret. Never use a customer token. Without the secret GET /metrics returns 403. Put the same token in /etc/prometheus/twiggy.token readable only by the scraper. Install [prometheus.yml](../ops/prometheus.yml) and [alerts.yml](../ops/alerts.yml) together. Both endpoints in the example assume localhost.
- Query `twiggy:route_p95_seconds:5m` for the approximate five-minute p95 by route. Histograms include streaming time. The nested MCP requests are independently measured. The error ratio counts HTTP requests including internal calls. Application-level upstream failures use a separate counter.
- A 5xx share above 5% with at least three errors in five minutes sustained for two minutes fires the error alert. Other rules cover a slow non-chat API, repeated handled failures and a failed scrape. Route notifications through an operator-controlled Alertmanager receiver. Confirm delivery with a staging outage before relying on it.

## Roll forward or roll back

The optional [release controller](../ops/release.py) targets one Linux systemd host. For managed hosting use the provider's release controls. The adapter expects a root-owned /srv/twiggy/release.py outside release directories, an unprivileged twiggy service account, /etc/twiggy/app.env, and the supplied [unit](../ops/twiggy.service). Use absolute database paths and one worker. No credentials belong in release folders.

Provision immutable /srv/twiggy/releases/RELEASE_ID directories containing the application and their own .venv. Bootstrap /srv/twiggy/active with the known-good release ID, then start the service and check readiness. For subsequent releases run as deployment operator

```sh
python3 /srv/twiggy/release.py deploy RELEASE_ID
```

A local lock serializes deploys. The controller changes the active pointer atomically and restarts the service. It probes /readyz up to 15 times. On failure it switches back, restarts and checks the old version, then reports a failed deployment. If recovery also fails, intervene immediately. The process restarts briefly interrupt traffic. Code rollback does not reverse schema changes, so release compatible schema changes first. [Tests](../tests/test_release.py) simulate a failed probe, recovery and successful promotion. A real systemd host drill remains outstanding.
