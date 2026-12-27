# Identity service

Use Python 3.11 in a virtual environment. Run `python -m pip install -r requirements.txt` and `python -m pytest -q`. Tests create temporary SQLite databases.

For a local smoke test on PowerShell run

```powershell
$env:DATABASE_URL = 'sqlite:///./dev.db'
python -m uvicorn twiggy.identity:create_app --factory --no-proxy-headers
```

For PostgreSQL inject DATABASE_URL using the postgresql+psycopg driver and secret storage. Schema creation on startup is for initial development. Use migrations and a least-privilege runtime account before deployment.

## Test token

```powershell
$base = 'http://127.0.0.1:8000'
$profile = @{diet='veg'; allergens=@('peanut'); city='Bengaluru'; budget=500}
$result = Invoke-RestMethod "$base/api/eval/token" -Method Post -ContentType application/json -Body ($profile | ConvertTo-Json)
$headers = @{Authorization="Bearer $($result.token)"}
Invoke-RestMethod "$base/api/me" -Headers $headers
```

Each call creates a fresh evaluator. Use synthetic profiles only. Send the bearer to /mcp on each request. Cookie-only authentication is rejected there. Never publish live tokens.

## Access rules

- POST /api/signup accepts email, password (15–256 characters) and a nested profile including address. POST /api/login accepts email and password. Use HTTPS for browser sessions.
- GET /api/me derives the profile from the session. POST /api/logout revokes only the presented credential. Other credentials expire independently after one hour.
- POST /api/token requires the customer session cookie and issues a separate bearer. Evaluators cannot mint additional tokens through this route.
- Unknown routes are denied. Use the same origin for browser and API. Keep browser sessions in Secure, HttpOnly, SameSite=Strict cookies.
- One process permits 120 requests per peer IP per minute, including at most 10 combined login and signup attempts. Fixed windows can burst at boundaries. Use an ingress body limit and shared rate enforcement before running multiple workers. Trust only known proxies.
- Passwords use Argon2id. Sessions store only token digests. Do not put provider credentials in the frontend. No LLM key is needed yet.

Before release verify PostgreSQL, prune expired sessions and synthetic accounts, and retest policy enforcement for every new commerce and MCP route.
