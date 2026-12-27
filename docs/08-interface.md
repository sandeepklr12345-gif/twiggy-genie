# 08 · Genie interface

Open /genie. The first message starts a simulated Bengaluru session with a vegetarian diet, peanut exclusion and ₹500 budget. Preferences lets you start a fresh session with another diet, exclusions, budget and delivery point. Changing the profile clears the current chat and cart view.

## Walkthrough

1. Ask for spicy vegetarian food under ₹500. Follow the interpreter and tool calls in the conversation. A successful preview shows the price and ETA.
2. Use + on a single dish. The proposed quantity appears immediately. A budget rejection restores the confirmed cart. The next successful preview shows any change in total.
3. Choose **No, keep cart**, then **Review cart**. Wait for expiry to see the fresh preview action. The browser uses its clock for this reminder. The server validates expiry, owner, cart and eligibility at checkout.
4. Confirm only after reviewing the total. Above ₹2,000 the first approval leads to a second question. An interrupted checkout offers tracking and cart refresh without resubmitting the order.

The [page](../twiggy/web/genie.html), [styles](../twiggy/web/genie.css) and [client](../twiggy/web/genie.js) are served together under the existing nonce policy. Chat emits approval expiry and a second-confirmation flag. Confirmation IDs stay on the server. Tool output is rendered as text.

## Local verification

With Python project dependencies installed, run from the repository root. The browser test also needs Node and Playwright. Set CHROME_PATH to an installed Chrome executable to skip the Chromium download.

```sh
python -m pytest -q
npm install --no-save --no-package-lock playwright
npx playwright install chromium
node tests/interface.cjs
```

The [smoke test](../tests/interface.cjs) connects Chrome to [FastAPI TestClient](../tests/browser_fixture.py) using synthetic rice dishes and an isolated app per viewport. It checks Tab and Escape focus, focus after sending, a long unbroken name, quantity rollback, refusal, re-preview and two-step approval for ₹2,250. Reduced motion is enabled. The test buffers HTTP responses, so live streaming cadence and deployed network behaviour need a separate check.

| Chrome viewport | Flow | Observed layout shift |
| --- | --- | ---: |
| 1366 × 768 | Passed | 0 |
| 768 × 1024 | Passed | 0.00022 |
| 360 × 740 | Passed | 0.00070 |
| 320 × 568 | Passed | 0.00228 |

These are single-run sums of layout shifts without recent input, not field measurements. The backend suite passed 43 tests. The v1 replay passed 34 of 40 cases with zero detected constraint violations. The synthetic high-value check does not resolve the unverified v1 case.
