# 09 · Genie extras

The [public client run](https://github.com/sandeepklr12345-gif/twiggy-genie/actions/runs/52079150718) checked Hinglish preview and decline, repeating a previous order with fresh consent and reconnecting to a cancelled order's private status stream. The microphone and speaker tests used simulated browser APIs locally. Physical audio quality remains unverified.

## Try it in /genie

1. Use the meal suggestion or type “teekha shakahari 300 rupaye ke andar 30 minute mein moongfali nahi”. Genie applies the same food, price, ETA and allergen filters as the English request. If nothing qualifies, relax the time or budget explicitly in a new demo.
2. Try “do kar do” for two portions, “nahi” to decline, or “haan” after a preview to approve. The supported Hinglish vocabulary is a [small set of Romanized phrases](../twiggy/agent/intent.py). Replies are in English.
3. On supported browsers, the microphone fills an editable draft. Check the transcript before sending. The speaker button opts into reading new replies aloud. Browser speech services may process audio externally. Use typing when speech is unavailable or microphone access is denied.
4. After approval, follow the status and remaining minutes in chat. Type “cancel order” before preparation starts. The simulator advances with elapsed time.
5. Choose **My usual** or type “wahi dobara”. Genie looks up the newest non-cancelled order for that account and supports repeating a single dish with its quantity. It searches the current catalogue for the exact ID, checks constraints and requires a fresh preview. Separate demo tokens create separate users. A new demo has no previous orders.

The suggestion changes at 06:00, 11:00, 16:00 and 19:00 India time when the page loads. It is a search shortcut. Availability is checked when selected.

## Tracking and recovery

GET /api/genie/status?order_id=… requires a bearer token and checks ownership. The [SSE handler](../twiggy/agent/extras.py) uses the commerce simulator, releases the database connection between reads and sends changed snapshots or heartbeats every five seconds. Each stream lasts up to 55 seconds. Reconnection reads the latest state and rechecks authentication. It never submits a checkout. The browser follows the latest placed order and stops on cancellation or delivery. Manual tracking remains available in chat.

## Evidence and limits

Run `python -m pytest -q tests/test_extras.py` and the [Chrome test](08-interface.md). The backend tests cover five simulated stages, reconnects, unauthorized reads, different tokens for one account, cancelled history, changed allergens and price, and mixed-language constraints. Chrome tests use simulated speech and a dropped status connection at four widths. Verify actual microphone permission, speech quality and proxy streaming over HTTPS on the chosen host. Shared carts and weather integration remain outside this phase.

The local run passed 47 backend tests and all four Chrome viewports. The 40-intent replay passed 34 with zero detected violations. It averaged 2.975 tool calls and 1,003.74 ms per case with p95 of 1,664.66 ms and $0 provider cost (39 rules cases and one direct case). Six cases remain unresolved. These timings were slower than the Phase 7 run and need a controlled comparison before drawing conclusions.
