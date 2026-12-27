# 01 · Identity and authorization

See [security setup](../SECURITY_SETUP.md) for token commands. [twiggy/identity.py](../twiggy/identity.py) creates sessions and registers a deny-by-default method and path policy.

| Caller | Permitted operations |
| --- | --- |
| Anonymous | Signup, login, fresh synthetic evaluator, demo page and health probes |
| Customer | Own profile, logout, commerce, chat and MCP. Session cookie required to mint an additional bearer |
| Evaluator | Own synthetic profile, logout, commerce, chat and MCP |
| Metrics collector | GET /metrics using its own bearer secret |

A bearer token is an opaque random credential. Its digest, owner and deadline are stored server side. Sign-up hashes the password with Argon2id. A browser login cookie is Secure, HttpOnly and SameSite Strict. MCP and chat require a bearer even if a cookie exists. The request body cannot supply a user role or an owner ID.

Rate limits use the peer address and a one-minute window. The trade-off is local counters per process. A public reverse proxy must preserve the client address securely. Never trust arbitrary forwarding headers. Public demo users and expired sessions need a retention policy before sustained use.

Run `python -m pytest tests/test_identity.py tests/test_mcp.py -q` to verify isolation, malformed credentials, expiry, revocation and rate limits.
