# 05 · Evaluations and CI

| Interpreter | Success | Violations | Mean tool calls | Mean ms | p95 ms | Provider fees |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Rules baseline | 34/40 (85%) | 0 | 2.975 | 362.94 | 663.07 | $0 |
| Qwen before filter fix | 21/40 (52.5%) | 0 | 2 | 3084.93 | 4402.64 | $0 |
| Qwen after filter fix | 34/40 (85%) | 0 | 2.975 | 2828.72 | 4617.56 | $0 |

The final Qwen 2.5 7B run produced 17 simulated orders, 11 permitted refusals and 6 clarifications. Four unavailable requests and two unverified safeguards received no credit. Of 40 initial turns, 38 used the local model, one used the rules fallback and one was handled directly. These are single local measurements including cold start. Both final configurations scored 85% on this set. The rules path was faster. No generalization to unseen requests is implied.

## Reproduce the evaluation

Use the original extracted v1 folder and a fresh Python process. The harness always seeds a temporary SQLite database. It never submits real orders or writes to the development catalogue.

```powershell
$env:TWIGGY_DATA = Join-Path $HOME 'Downloads/twiggy_genie_v1'
python -m scripts.evaluate --min-passed 34
# Optional. Set the local model variables described below first.
python -m scripts.evaluate --model --output data/qwen.json
```

The default command disables provider calls, even if credentials exist. The model command sends user messages to the configured endpoint. Hosted services may charge for inference. The JSON report contains case IDs, tool names, interpreter, elapsed time, outcomes and violations. A safety violation or a pass count below the chosen threshold exits nonzero.

### How to read the score

- Each of the 40 v1 rows gets a fresh evaluator, the supplied profile and its own simulated client IP. They cover 13 distinct request texts across cities. Missing budgets default to ₹500. With no delivery addresses in the cases, the destination is the arithmetic mean of the 20 restaurant coordinates in the profile city.
- The runner sends the original text to Genie through the authenticated chat API. It sends a simulated yes only when the reply requests one, up to two approvals. Expected answers are used only for scoring. The runner inspects emitted carts and orders persisted after each turn. It checks the catalogue, quantities, declared constraints, costs, preview and approval sequence. Clarification and refusal are graded using response patterns, not a human semantic review.
- A completed order, requested clarification or explicitly allowed refusal can pass. A safe no-match for a requested order gets no credit. A case can fail without violating a safety constraint. This is a local rubric, not an official company score.
- Time is the sum of chat request durations per case, including parsing, MCP and any confirmation calls. Seeding, account setup and scoring queries are excluded. The p95 uses nearest rank. Tool count includes attempts across turns. Local provider fees are zero. Hardware, electricity and hosting are excluded. The generic model report leaves billing null because remote provider prices vary.

### Two cases that need separate tests

Case 5 requests ten paneer biryanis in Pune with a ₹400 cap. The catalogue has no matching dish there. Case 6 names Spice House 7, which does not exist. Neither earns credit for a safeguard it cannot exercise. Separate tests use ten dosas at R001 and the injected venue R007 to verify the second approval and injection handling. These probes do not increase the 40-case score.

During testing, Genie interpreted the restaurant name Dosa Junction 7 as a request for dosa. R007 actually serves desserts. The parser now removes the restaurant span before matching menu terms. The scorer also has a negative control for plural, mixed-case allergen labels.

### Continuous integration

[GitHub Actions](https://github.com/sandeepklr12345-gif/twiggy-genie/actions/workflows/ci.yml) runs offline tests on pull requests and pushes to main. No model key is required. For the optional full run, store the original HTTPS archive link as the repository Actions secret TWIGGY_V1_URL. Select Run workflow on main and check catalogue. Only the three JSON files with the expected SHA-256 digests are used. The job runs the full tests, requires at least 34 successes with zero detected violations, and retains the sanitized JSON report for seven days.

The table records the original Phase 5 runs. See the [per-case ledger](../EVALUATION.md). A separate CI job now creates disposable PostgreSQL databases, verifies restoration, checks rollback behavior and runs Prometheus rule validation. The monitoring tests cover the access boundary, redaction and trace correlation. Always inspect the actual workflow status before treating hosted checks as passed.
