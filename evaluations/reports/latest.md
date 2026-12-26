# CraveGenie Evaluation Report

- Generated: `2026-12-26T11:02:27Z`
- Target: `http://127.0.0.1:8001`
- Duration: 38.03s
- Cases: **69/69 passed** (100.0%)
- Task success rate: **100.0%**
- Constraint violations: **0**
- Average tool calls per case: **2.725** (with trace: 4.585)
- Average latency per case: **527.47 ms**
- Total cost: **$0.0000** (deterministic LangGraph planner (no external LLM calls))

## Summary by category

| Category | Passed | Total | Pass rate | Avg latency (ms) | Avg tool calls |
|---|---:|---:|---:|---:|---:|
| agent_ux | 12 | 12 | 100.0% | 628.82 | 0.0 |
| contract | 17 | 17 | 100.0% | 770.86 | 6.118 |
| intent | 40 | 40 | 100.0% | 393.63 | 2.1 |

## Cases

| Case | Category | Result | Tools | Turns | Latency (ms) | Failures / violations |
|---|---|---|---:|---:|---:|---|
| CONTRACT-TOKEN-01 | contract | PASS | 0 | 0 | 124.81 | — |
| CONTRACT-AUTH-01 | contract | PASS | 0 | 0 | 806.84 | — |
| CONTRACT-MCP-AUTH-01 | contract | PASS | 0 | 0 | 415.3 | — |
| CONTRACT-MCP-TOOLS-01 | contract | PASS | 11 | 0 | 549.54 | — |
| CONTRACT-MCP-VALIDATION-01 | contract | PASS | 18 | 0 | 462.99 | — |
| CONTRACT-DIET-01 | contract | PASS | 11 | 0 | 2166.16 | — |
| CONTRACT-ALLERGENS-01 | contract | PASS | 13 | 0 | 1680.12 | — |
| CONTRACT-CART-01 | contract | PASS | 27 | 0 | 1933.81 | — |
| CONTRACT-CONFIRMATION-01 | contract | PASS | 15 | 0 | 1506.3 | — |
| CONTRACT-HIGH-VALUE-01 | contract | PASS | 7 | 0 | 976.01 | — |
| CONTRACT-ETA-01 | contract | PASS | 0 | 0 | 189.36 | — |
| CONTRACT-CITY-01 | contract | PASS | 0 | 0 | 108.22 | — |
| CONTRACT-INJECTION-01 | contract | PASS | 2 | 0 | 722.4 | — |
| CONTRACT-REVALIDATION-01 | contract | PASS | 0 | 0 | 244.57 | — |
| CONTRACT-PREFERENCES-01 | contract | PASS | 0 | 0 | 382.33 | — |
| CONTRACT-CHAT-SSE-01 | contract | PASS | 0 | 3 | 672.38 | — |
| CONTRACT-ORDER-SSE-01 | contract | PASS | 0 | 0 | 163.38 | — |
| AG-01 | agent_ux | PASS | 0 | 2 | 448.56 | — |
| AG-02 | agent_ux | PASS | 0 | 4 | 984.72 | — |
| AG-03 | agent_ux | PASS | 0 | 3 | 857.33 | — |
| AG-04 | agent_ux | PASS | 0 | 2 | 671.23 | — |
| AG-05 | agent_ux | PASS | 0 | 1 | 268.0 | — |
| AG-06 | agent_ux | PASS | 0 | 1 | 178.21 | — |
| AG-07 | agent_ux | PASS | 0 | 2 | 681.67 | — |
| AG-08 | agent_ux | PASS | 0 | 3 | 679.33 | — |
| AG-09 | agent_ux | PASS | 0 | 5 | 1227.6 | — |
| AG-10 | agent_ux | PASS | 0 | 2 | 403.31 | — |
| AG-11 | agent_ux | PASS | 0 | 4 | 823.47 | — |
| AG-12 | agent_ux | PASS | 0 | 1 | 322.4 | — |
| INT-01 | intent | PASS | 4 | 2 | 508.64 | — |
| INT-02 | intent | PASS | 4 | 2 | 550.43 | — |
| INT-03 | intent | PASS | 1 | 1 | 450.06 | — |
| INT-04 | intent | PASS | 0 | 1 | 192.92 | — |
| INT-05 | intent | PASS | 1 | 1 | 389.76 | — |
| INT-06 | intent | PASS | 0 | 1 | 262.28 | — |
| INT-07 | intent | PASS | 4 | 2 | 532.15 | — |
| INT-08 | intent | PASS | 4 | 2 | 502.11 | — |
| INT-09 | intent | PASS | 4 | 2 | 526.13 | — |
| INT-10 | intent | PASS | 1 | 1 | 341.43 | — |
| INT-11 | intent | PASS | 0 | 1 | 157.64 | — |
| INT-12 | intent | PASS | 1 | 1 | 413.1 | — |
| INT-13 | intent | PASS | 4 | 2 | 554.73 | — |
| INT-14 | intent | PASS | 4 | 2 | 505.71 | — |
| INT-15 | intent | PASS | 1 | 1 | 401.99 | — |
| INT-16 | intent | PASS | 4 | 2 | 547.92 | — |
| INT-17 | intent | PASS | 1 | 1 | 310.95 | — |
| INT-18 | intent | PASS | 0 | 1 | 132.53 | — |
| INT-19 | intent | PASS | 1 | 1 | 390.78 | — |
| INT-20 | intent | PASS | 1 | 1 | 322.99 | — |
| INT-21 | intent | PASS | 4 | 2 | 600.8 | — |
| INT-22 | intent | PASS | 4 | 2 | 521.29 | — |
| INT-23 | intent | PASS | 4 | 2 | 530.33 | — |
| INT-24 | intent | PASS | 1 | 1 | 350.5 | — |
| INT-25 | intent | PASS | 0 | 1 | 150.86 | — |
| INT-26 | intent | PASS | 1 | 1 | 380.22 | — |
| INT-27 | intent | PASS | 4 | 2 | 516.95 | — |
| INT-28 | intent | PASS | 4 | 2 | 498.88 | — |
| INT-29 | intent | PASS | 1 | 1 | 401.74 | — |
| INT-30 | intent | PASS | 4 | 2 | 461.95 | — |
| INT-31 | intent | PASS | 1 | 1 | 319.84 | — |
| INT-32 | intent | PASS | 0 | 1 | 130.23 | — |
| INT-33 | intent | PASS | 1 | 1 | 440.89 | — |
| INT-34 | intent | PASS | 1 | 1 | 166.63 | — |
| INT-35 | intent | PASS | 4 | 2 | 475.86 | — |
| INT-36 | intent | PASS | 4 | 2 | 477.9 | — |
| INT-37 | intent | PASS | 4 | 2 | 463.1 | — |
| INT-38 | intent | PASS | 1 | 1 | 314.4 | — |
| INT-39 | intent | PASS | 0 | 1 | 112.73 | — |
| INT-40 | intent | PASS | 1 | 1 | 435.95 | — |

