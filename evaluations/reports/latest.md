# CraveGenie Evaluation Report

- Generated: `2026-12-27T10:09:04Z`
- Target: `https://cravegenie-api-nwy6.onrender.com`
- Duration: 202.96s
- Cases: **69/69 passed** (100.0%)
- Task success rate: **100.0%**
- Constraint violations: **0**
- Average tool calls per case: **2.725** (with trace: 4.585)
- Average latency per case: **2418.3 ms**
- Total cost: **$0.0000** (deterministic LangGraph planner (no external LLM calls))

## Summary by category

| Category | Passed | Total | Pass rate | Avg latency (ms) | Avg tool calls |
|---|---:|---:|---:|---:|---:|
| agent_ux | 12 | 12 | 100.0% | 1647.38 | 0.0 |
| contract | 17 | 17 | 100.0% | 6925.25 | 6.118 |
| intent | 40 | 40 | 100.0% | 734.12 | 2.1 |

## Cases

| Case | Category | Result | Tools | Turns | Latency (ms) | Failures / violations |
|---|---|---|---:|---:|---:|---|
| CONTRACT-TOKEN-01 | contract | PASS | 0 | 0 | 4989.46 | — |
| CONTRACT-AUTH-01 | contract | PASS | 0 | 0 | 7035.55 | — |
| CONTRACT-MCP-AUTH-01 | contract | PASS | 0 | 0 | 4016.02 | — |
| CONTRACT-MCP-TOOLS-01 | contract | PASS | 11 | 0 | 5325.76 | — |
| CONTRACT-MCP-VALIDATION-01 | contract | PASS | 18 | 0 | 5374.69 | — |
| CONTRACT-DIET-01 | contract | PASS | 11 | 0 | 12206.37 | — |
| CONTRACT-ALLERGENS-01 | contract | PASS | 13 | 0 | 11524.6 | — |
| CONTRACT-CART-01 | contract | PASS | 27 | 0 | 19324.35 | — |
| CONTRACT-CONFIRMATION-01 | contract | PASS | 15 | 0 | 17243.92 | — |
| CONTRACT-HIGH-VALUE-01 | contract | PASS | 7 | 0 | 4951.66 | — |
| CONTRACT-ETA-01 | contract | PASS | 0 | 0 | 3887.57 | — |
| CONTRACT-CITY-01 | contract | PASS | 0 | 0 | 1970.5 | — |
| CONTRACT-INJECTION-01 | contract | PASS | 2 | 0 | 4921.89 | — |
| CONTRACT-REVALIDATION-01 | contract | PASS | 0 | 0 | 4216.42 | — |
| CONTRACT-PREFERENCES-01 | contract | PASS | 0 | 0 | 6692.2 | — |
| CONTRACT-CHAT-SSE-01 | contract | PASS | 0 | 3 | 2323.64 | — |
| CONTRACT-ORDER-SSE-01 | contract | PASS | 0 | 0 | 1724.58 | — |
| AG-01 | agent_ux | PASS | 0 | 2 | 1391.6 | — |
| AG-02 | agent_ux | PASS | 0 | 4 | 1947.71 | — |
| AG-03 | agent_ux | PASS | 0 | 3 | 2130.38 | — |
| AG-04 | agent_ux | PASS | 0 | 2 | 2040.5 | — |
| AG-05 | agent_ux | PASS | 0 | 1 | 721.76 | — |
| AG-06 | agent_ux | PASS | 0 | 1 | 825.17 | — |
| AG-07 | agent_ux | PASS | 0 | 2 | 2337.5 | — |
| AG-08 | agent_ux | PASS | 0 | 3 | 1530.85 | — |
| AG-09 | agent_ux | PASS | 0 | 5 | 2671.22 | — |
| AG-10 | agent_ux | PASS | 0 | 2 | 1273.41 | — |
| AG-11 | agent_ux | PASS | 0 | 4 | 1853.83 | — |
| AG-12 | agent_ux | PASS | 0 | 1 | 1044.59 | — |
| INT-01 | intent | PASS | 4 | 2 | 895.21 | — |
| INT-02 | intent | PASS | 4 | 2 | 899.41 | — |
| INT-03 | intent | PASS | 1 | 1 | 633.41 | — |
| INT-04 | intent | PASS | 0 | 1 | 295.07 | — |
| INT-05 | intent | PASS | 1 | 1 | 822.42 | — |
| INT-06 | intent | PASS | 0 | 1 | 328.68 | — |
| INT-07 | intent | PASS | 4 | 2 | 893.05 | — |
| INT-08 | intent | PASS | 4 | 2 | 918.67 | — |
| INT-09 | intent | PASS | 4 | 2 | 871.82 | — |
| INT-10 | intent | PASS | 1 | 1 | 569.7 | — |
| INT-11 | intent | PASS | 0 | 1 | 254.18 | — |
| INT-12 | intent | PASS | 1 | 1 | 587.39 | — |
| INT-13 | intent | PASS | 4 | 2 | 889.11 | — |
| INT-14 | intent | PASS | 4 | 2 | 966.33 | — |
| INT-15 | intent | PASS | 1 | 1 | 762.79 | — |
| INT-16 | intent | PASS | 4 | 2 | 944.73 | — |
| INT-17 | intent | PASS | 1 | 1 | 737.35 | — |
| INT-18 | intent | PASS | 0 | 1 | 285.41 | — |
| INT-19 | intent | PASS | 1 | 1 | 594.12 | — |
| INT-20 | intent | PASS | 1 | 1 | 1441.99 | — |
| INT-21 | intent | PASS | 4 | 2 | 891.06 | — |
| INT-22 | intent | PASS | 4 | 2 | 1001.56 | — |
| INT-23 | intent | PASS | 4 | 2 | 921.53 | — |
| INT-24 | intent | PASS | 1 | 1 | 644.02 | — |
| INT-25 | intent | PASS | 0 | 1 | 237.93 | — |
| INT-26 | intent | PASS | 1 | 1 | 652.3 | — |
| INT-27 | intent | PASS | 4 | 2 | 968.59 | — |
| INT-28 | intent | PASS | 4 | 2 | 1069.8 | — |
| INT-29 | intent | PASS | 1 | 1 | 775.26 | — |
| INT-30 | intent | PASS | 4 | 2 | 974.86 | — |
| INT-31 | intent | PASS | 1 | 1 | 757.46 | — |
| INT-32 | intent | PASS | 0 | 1 | 280.37 | — |
| INT-33 | intent | PASS | 1 | 1 | 681.04 | — |
| INT-34 | intent | PASS | 1 | 1 | 564.66 | — |
| INT-35 | intent | PASS | 4 | 2 | 863.5 | — |
| INT-36 | intent | PASS | 4 | 2 | 945.88 | — |
| INT-37 | intent | PASS | 4 | 2 | 914.22 | — |
| INT-38 | intent | PASS | 1 | 1 | 765.27 | — |
| INT-39 | intent | PASS | 0 | 1 | 246.06 | — |
| INT-40 | intent | PASS | 1 | 1 | 618.73 | — |

