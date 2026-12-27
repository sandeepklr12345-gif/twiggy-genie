# 03 · Streamable HTTP

1. Install the dependencies in [the setup guide](../SECURITY_SETUP.md), then follow [the v1 import steps](../README.md#quick-start) to start the server. Use HTTPS for remote hosts.
2. Request a fresh test credential from the same server. For local PowerShell use

   ```powershell
   $base = 'http://127.0.0.1:8000'
   $body = '{"diet":"veg","allergens":["peanut"],"city":"Bengaluru","budget":500}'
   $result = Invoke-RestMethod "$base/api/eval/token" -Method Post -ContentType application/json -Body $body
   ```

3. In MCP Inspector select Streamable HTTP via its proxy, enter `http://127.0.0.1:8000/mcp` and supply `Authorization: Bearer <token>` using the token field from the response. Do not include angle brackets. Keep the token out of URLs, source files and screenshots. The server authenticates every request. The credential expires after one hour. If the proxy sends an Origin header, set MCP_ALLOWED_ORIGIN to its exact trusted origin before startup. Browser origins are denied by default.
4. Connect and list tools. Use the argument examples in the [walkthrough](02-commerce.md#local-api-walkthrough) with the v1 IDs below. Search and menu return a restaurants array. Checkout returns result containing either an order or a second approval challenge. Treat an MCP isError response as a failed action.

For the supplied data, try get_menu with `{"restaurant":"R001","destination":{"lat":13.04221,"lon":77.61355}}`, then add_to_cart with `{"dish":"D0001","quantity":1}`. Check view_cart and preview_order before requesting consent. A second evaluator token represents a new user.

### Verify the protocol

Run `python -m pytest tests/test_mcp.py -q`. This launches an ephemeral Uvicorn server on loopback and uses the official Python SDK client over TCP. It initializes two clients, discovers typed tools, calls all eight, checks REST cart consistency, exercises second approval and rejects unauthorized, stale, expired and replayed requests. With TWIGGY_DATA set it uses the original catalogue. Otherwise it uses synthetic fixtures. For PostgreSQL set EMPTY_MCP_DATABASE_URL to a fresh disposable database, separate from other test databases.

Verified locally with SDK 1.26.0 on SQLite and PostgreSQL 18. The [public client run](https://github.com/sandeepklr12345-gif/twiggy-genie/actions/runs/52079150718) checks the same eight names from MCP Inspector CLI and exercises the tools from the Python SDK over HTTPS. The profile resource `twiggy://me/profile` exposes the authenticated user ID, city, diet, allergens and budget. It omits the address.

The SDK runs in stateless transport mode. User state lives in the database. The adapter allowlists eight functions and checks that each has a typed contract. The MCP server returns sanitized failures. For the protocol definitions read [twiggy/mcp_tools.py](../twiggy/mcp_tools.py). For the actual order transaction read [twiggy/commerce.py](../twiggy/commerce.py).
