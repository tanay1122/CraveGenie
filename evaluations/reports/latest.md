# CraveGenie Evaluation Report

- Generated: `2026-12-24T11:41:55Z`
- Target: `http://127.0.0.1:8000`
- Duration: 44.06s
- Cases: **69/69 passed** (100.0%)
- Task success rate: **100.0%**
- Constraint violations: **0**
- Average tool calls per case: **2.725** (with trace: 4.585)
- Average latency per case: **618.45 ms**
- Total cost: **$0.0000** (deterministic LangGraph planner (no external LLM calls))

## Summary by category

| Category | Passed | Total | Pass rate | Avg latency (ms) | Avg tool calls |
|---|---:|---:|---:|---:|---:|
| agent_ux | 12 | 12 | 100.0% | 663.53 | 0.0 |
| contract | 17 | 17 | 100.0% | 1056.8 | 6.118 |
| intent | 40 | 40 | 100.0% | 418.62 | 2.1 |

## Cases

| Case | Category | Result | Tools | Turns | Latency (ms) | Failures / violations |
|---|---|---|---:|---:|---:|---|
| CONTRACT-TOKEN-01 | contract | PASS | 0 | 0 | 233.9 | — |
| CONTRACT-AUTH-01 | contract | PASS | 0 | 0 | 1091.7 | — |
| CONTRACT-MCP-AUTH-01 | contract | PASS | 0 | 0 | 807.32 | — |
| CONTRACT-MCP-TOOLS-01 | contract | PASS | 11 | 0 | 1007.68 | — |
| CONTRACT-MCP-VALIDATION-01 | contract | PASS | 18 | 0 | 858.32 | — |
| CONTRACT-DIET-01 | contract | PASS | 11 | 0 | 4010.16 | — |
| CONTRACT-ALLERGENS-01 | contract | PASS | 13 | 0 | 3175.34 | — |
| CONTRACT-CART-01 | contract | PASS | 27 | 0 | 1967.34 | — |
| CONTRACT-CONFIRMATION-01 | contract | PASS | 15 | 0 | 1489.44 | — |
| CONTRACT-HIGH-VALUE-01 | contract | PASS | 7 | 0 | 930.64 | — |
| CONTRACT-ETA-01 | contract | PASS | 0 | 0 | 214.7 | — |
| CONTRACT-CITY-01 | contract | PASS | 0 | 0 | 126.76 | — |
| CONTRACT-INJECTION-01 | contract | PASS | 2 | 0 | 703.35 | — |
| CONTRACT-REVALIDATION-01 | contract | PASS | 0 | 0 | 198.48 | — |
| CONTRACT-PREFERENCES-01 | contract | PASS | 0 | 0 | 315.89 | — |
| CONTRACT-CHAT-SSE-01 | contract | PASS | 0 | 3 | 741.86 | — |
| CONTRACT-ORDER-SSE-01 | contract | PASS | 0 | 0 | 92.72 | — |
| AG-01 | agent_ux | PASS | 0 | 2 | 492.62 | — |
| AG-02 | agent_ux | PASS | 0 | 4 | 1007.41 | — |
| AG-03 | agent_ux | PASS | 0 | 3 | 866.21 | — |
| AG-04 | agent_ux | PASS | 0 | 2 | 690.44 | — |
| AG-05 | agent_ux | PASS | 0 | 1 | 260.4 | — |
| AG-06 | agent_ux | PASS | 0 | 1 | 173.14 | — |
| AG-07 | agent_ux | PASS | 0 | 2 | 747.11 | — |
| AG-08 | agent_ux | PASS | 0 | 3 | 741.04 | — |
| AG-09 | agent_ux | PASS | 0 | 5 | 1313.05 | — |
| AG-10 | agent_ux | PASS | 0 | 2 | 426.72 | — |
| AG-11 | agent_ux | PASS | 0 | 4 | 926.15 | — |
| AG-12 | agent_ux | PASS | 0 | 1 | 318.03 | — |
| INT-01 | intent | PASS | 4 | 2 | 565.12 | — |
| INT-02 | intent | PASS | 4 | 2 | 570.42 | — |
| INT-03 | intent | PASS | 1 | 1 | 425.62 | — |
| INT-04 | intent | PASS | 0 | 1 | 184.96 | — |
| INT-05 | intent | PASS | 1 | 1 | 416.98 | — |
| INT-06 | intent | PASS | 0 | 1 | 260.2 | — |
| INT-07 | intent | PASS | 4 | 2 | 520.02 | — |
| INT-08 | intent | PASS | 4 | 2 | 529.93 | — |
| INT-09 | intent | PASS | 4 | 2 | 568.35 | — |
| INT-10 | intent | PASS | 1 | 1 | 344.6 | — |
| INT-11 | intent | PASS | 0 | 1 | 135.6 | — |
| INT-12 | intent | PASS | 1 | 1 | 464.52 | — |
| INT-13 | intent | PASS | 4 | 2 | 537.82 | — |
| INT-14 | intent | PASS | 4 | 2 | 565.42 | — |
| INT-15 | intent | PASS | 1 | 1 | 420.79 | — |
| INT-16 | intent | PASS | 4 | 2 | 533.55 | — |
| INT-17 | intent | PASS | 1 | 1 | 328.47 | — |
| INT-18 | intent | PASS | 0 | 1 | 120.25 | — |
| INT-19 | intent | PASS | 1 | 1 | 475.53 | — |
| INT-20 | intent | PASS | 1 | 1 | 355.98 | — |
| INT-21 | intent | PASS | 4 | 2 | 546.17 | — |
| INT-22 | intent | PASS | 4 | 2 | 552.48 | — |
| INT-23 | intent | PASS | 4 | 2 | 547.88 | — |
| INT-24 | intent | PASS | 1 | 1 | 350.48 | — |
| INT-25 | intent | PASS | 0 | 1 | 144.67 | — |
| INT-26 | intent | PASS | 1 | 1 | 484.51 | — |
| INT-27 | intent | PASS | 4 | 2 | 532.28 | — |
| INT-28 | intent | PASS | 4 | 2 | 536.73 | — |
| INT-29 | intent | PASS | 1 | 1 | 432.2 | — |
| INT-30 | intent | PASS | 4 | 2 | 549.05 | — |
| INT-31 | intent | PASS | 1 | 1 | 335.08 | — |
| INT-32 | intent | PASS | 0 | 1 | 135.47 | — |
| INT-33 | intent | PASS | 1 | 1 | 453.48 | — |
| INT-34 | intent | PASS | 1 | 1 | 207.93 | — |
| INT-35 | intent | PASS | 4 | 2 | 554.49 | — |
| INT-36 | intent | PASS | 4 | 2 | 569.47 | — |
| INT-37 | intent | PASS | 4 | 2 | 563.21 | — |
| INT-38 | intent | PASS | 1 | 1 | 353.68 | — |
| INT-39 | intent | PASS | 0 | 1 | 129.09 | — |
| INT-40 | intent | PASS | 1 | 1 | 442.48 | — |

