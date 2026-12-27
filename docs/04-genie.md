# 04 · Genie conversations

After [seeding the v1 catalogue and starting the server](../README.md#quick-start), open [Genie](http://127.0.0.1:8000/genie) and choose **Start new demo**. The page creates a fresh Bengaluru evaluator account with the chosen profile and delivery coordinates. It keeps the token in memory. Refreshing the page starts a new session.

Try “Order spicy vegetarian food under 500”, “Make it two”, then “Swap for something less spicy”. Check the cart, total and ETA. Reply “yes” to place the current preview or “no” to leave the cart unsubmitted. Try “track order” and “cancel order” before preparation starts.

The authenticated POST /api/genie endpoint takes `{"message":"order dosa","destination":{"lat":13.04221,"lon":77.61355}}` and streams newline-delimited JSON events (parser, tool, cart and reply). The LangGraph workflow uses the official MCP client with in-process HTTP transport to /mcp. Each operation passes through the same per-user checks as external clients. The UI renders event text without HTML interpolation. Replies stream by event, not token.

### Optional model configuration

The default interpreter uses rules and handles a limited vocabulary. For model-assisted extraction set GENIE_LLM_URL to a trusted OpenAI-compatible chat completions endpoint, GENIE_MODEL to its model ID and optionally GENIE_LLM_KEY in the server environment. For a local running Ollama instance with Qwen installed, use these PowerShell settings before starting Uvicorn.

```powershell
$env:GENIE_LLM_URL = 'http://127.0.0.1:11434/v1/chat/completions'
$env:GENIE_MODEL = 'qwen2.5:7b'
$env:GENIE_LLM_TIMEOUT = '180'
```

The provider receives the user's message for preference extraction. Use HTTPS for hosted providers. The model cannot invoke checkout, see restaurant descriptions or read confirmation IDs. Invalid model output or a provider timeout activates the rules fallback. The trace distinguishes model, rules and fallback. The automated conversation tests use rules, and a separate provider test uses mocked responses. A live local run with Qwen 2.5 7B and a 180-second cold-start timeout produced an unsubmitted ₹272 preview for spicy vegetarian food under ₹300 without peanuts. The model initially returned an empty dish name. The parser now treats blank optional names as absent while rejecting unknown fields.

This demo manages a single selected dish with multiple portions. Session preferences and pending approvals expire from worker memory after 30 minutes idle. Use one worker. Restarting clears conversation state while the database retains carts and orders. The commerce service enforces its own five-minute preview expiry. Public deployment and multi-worker session storage are pending.

## Ask or act

A vague request prompts one question. A quantity change requires a previous selection. A swap searches for a replacement and commits it atomically. A different delivery point invalidates the in-memory approval. A confirmation is accepted only for a pending preview and a narrow set of affirmative messages. The commerce service still checks owner, expiry, current price and eligibility.

The chat operates on a single selected dish at a time. Direct commerce clients can manage multiple lines. Memories are keyed by credential digest. The demo runs one worker. See [workflow code](../twiggy/agent/genie.py) and [conversation tests](../tests/test_genie.py).
