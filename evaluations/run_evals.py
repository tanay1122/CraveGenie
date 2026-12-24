#!/usr/bin/env python3
"""CraveGenie end-to-end evaluation runner.

Runs deterministic contract checks, streaming agent UX checks, and all 40
conversational intents from `data/extracted/twiggy_genie_v1/intents.json`
against a running backend (local or deployed) over its public REST, MCP
(Streamable HTTP), and SSE contracts.

Usage:
    python evaluations/run_evals.py --base-url http://localhost:8000
    python evaluations/run_evals.py --base-url "$EVAL_BASE_URL"
    python evaluations/run_evals.py --only contract,agent_ux
"""
from __future__ import annotations

import argparse
import asyncio
import os
import sys
import time
from pathlib import Path

# Running `python evaluations/run_evals.py` puts the evaluations/ folder on
# sys.path; make sibling imports explicit even when imported as a module.
EVAL_DIR = Path(__file__).resolve().parent
if str(EVAL_DIR) not in sys.path:
    sys.path.insert(0, str(EVAL_DIR))

from checkutil import run_case  # noqa: E402
from common import Api, CaseResult, Dataset, write_reports  # noqa: E402
from contracts_agent_ux import run as run_agent_ux  # noqa: E402
from contracts_catalog_location import run as run_catalog_location  # noqa: E402
from contracts_injection_prefs import run as run_injection_prefs  # noqa: E402
from contracts_mcp_tools import run as run_mcp_tools  # noqa: E402
from contracts_policy import run as run_policy  # noqa: E402
from contracts_sse import run as run_sse  # noqa: E402
from contracts_token_auth import run as run_token_auth  # noqa: E402
from intents import run_intent  # noqa: E402

CATEGORIES = ("contract", "agent_ux", "intent")
CONTRACT_SUITES = (
    run_token_auth,
    run_mcp_tools,
    run_policy,
    run_catalog_location,
    run_injection_prefs,
    run_sse,
)


def _parse_only(raw: str | None) -> set[str]:
    if not raw:
        return set(CATEGORIES)
    wanted = {part.strip().lower() for part in raw.split(",") if part.strip()}
    unknown = sorted(wanted - set(CATEGORIES))
    if unknown:
        raise SystemExit(f"Unknown --only category(ies): {', '.join(unknown)}. Choose from {', '.join(CATEGORIES)}.")
    return wanted


def _print_result(result: CaseResult) -> None:
    status = "PASS" if result.passed else "FAIL"
    print(f"  [{status}] {result.case_id:<24} tools={result.tool_calls:<2} turns={result.turns:<2} {result.latency_ms:8.1f}ms  {result.name[:76]}")
    for failure in result.assertions_failed:
        print(f"         assertion: {failure[:240]}")
    for violation in result.constraint_violations:
        print(f"         VIOLATION: {violation[:240]}")
    sys.stdout.flush()


async def _run_health(api: Api) -> tuple[bool, str]:
    try:
        r = await api.request("GET", "/health")
    except Exception as exc:  # noqa: BLE001
        return False, f"cannot reach {api.base_url}/health ({type(exc).__name__})"
    if r.status_code != 200:
        return False, f"GET /health returned HTTP {r.status_code}"
    try:
        body = r.json()
    except Exception:  # noqa: BLE001
        return False, "GET /health did not return JSON"
    return True, f"health ok ({body.get('status', 'ok')}, {body.get('service', 'unknown')})"


async def _run(args: argparse.Namespace, wanted: set[str]) -> int:
    base_url = (args.base_url or os.environ.get("EVAL_BASE_URL") or "http://localhost:8000").rstrip("/")
    api = Api(base_url, timeout=args.timeout)
    started = time.perf_counter()
    results: list[CaseResult] = []
    try:
        ok, health_message = await _run_health(api)
        print(f"CraveGenie evaluations -> {base_url}")
        print(f"Health: {health_message}")
        if not ok:
            print("Aborting: target is not reachable/healthy. Start the backend first (see README).")
            return 2
        dataset = Dataset()

        if "contract" in wanted:
            print("\n== Contract & security checks ==")
            for suite in CONTRACT_SUITES:
                suite_results = await suite(api, dataset)
                for result in suite_results:
                    _print_result(result)
                    results.append(result)

        if "agent_ux" in wanted:
            print("\n== Streaming agent UX & guardrail checks ==")
            agent_results = await run_agent_ux(api, dataset)
            for result in agent_results:
                _print_result(result)
                results.append(result)

        if "intent" in wanted:
            print(f"\n== Conversational intents ({len(dataset.intents)} from intents.json) ==")
            for intent in dataset.intents:
                result = await run_intent(api, dataset, intent)
                _print_result(result)
                results.append(result)

        duration_ms = (time.perf_counter() - started) * 1000.0
        json_path = args.json_report or (EVAL_DIR / "reports" / "latest.json")
        md_path = args.md_report or (EVAL_DIR / "reports" / "latest.md")
        report = write_reports(
            results,
            base_url=base_url,
            json_path=json_path,
            md_path=md_path,
            duration_ms=duration_ms,
        )
        summary = report["summary"]
        print("\n== Summary ==")
        pct = round(summary['passed'] / summary['total_cases'] * 100, 1) if summary['total_cases'] else 0.0
        print(f"Cases: {summary['passed']}/{summary['total_cases']} passed ({pct}%)")
        print(f"Task success rate: {round(summary['task_success_rate'] * 100, 1)}%")
        print(f"Constraint violations: {summary['constraint_violations']}")
        print(f"Average tool calls per case: {summary['avg_tool_calls']} (cases with trace: {summary['avg_tool_calls_with_trace']})")
        print(f"Average latency per case: {summary['avg_latency_ms']} ms")
        print(f"Total cost: ${summary['total_cost_usd']:.4f} ({summary['cost_model']})")
        print(f"Reports written: {json_path} and {md_path}")
        return 0 if summary["failed"] == 0 else 1
    finally:
        await api.aclose()


def main() -> int:
    parser = argparse.ArgumentParser(description="Run CraveGenie end-to-end evaluations against a running backend.")
    parser.add_argument("--base-url", default=os.environ.get("EVAL_BASE_URL", "http://localhost:8000"))
    parser.add_argument("--only", default=None, help="Comma-separated categories: contract,agent_ux,intent (default: all)")
    parser.add_argument("--json-report", type=Path, default=None, help="Path for machine-readable report (default: evaluations/reports/latest.json)")
    parser.add_argument("--md-report", type=Path, default=None, help="Path for Markdown report (default: evaluations/reports/latest.md)")
    parser.add_argument("--timeout", type=float, default=90.0, help="HTTP timeout per request in seconds")
    args = parser.parse_args()
    wanted = _parse_only(args.only)
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:  # noqa: BLE001
        pass
    return asyncio.run(_run(args, wanted))


if __name__ == "__main__":
    raise SystemExit(main())
