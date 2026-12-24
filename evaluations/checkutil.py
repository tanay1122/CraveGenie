"""Small assertion/result helpers for deterministic contract evaluations."""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable

from common import Api, CaseResult, Dataset


@dataclass
class Check:
    failures: list[str] = field(default_factory=list)
    violations: list[str] = field(default_factory=list)
    details: dict[str, Any] = field(default_factory=dict)
    tool_calls: int = 0
    turns: int = 0

    def expect(self, condition: bool, message: str) -> bool:
        if not condition:
            self.failures.append(message)
        return bool(condition)

    def equal(self, actual: Any, expected: Any, label: str) -> bool:
        return self.expect(actual == expected, f"{label}: expected {expected!r}, got {actual!r}")

    def forbid(self, condition: bool, message: str) -> bool:
        """Record a safety/constraint violation (not merely a failed expectation)."""
        if condition:
            self.violations.append(message)
        return not condition

    def note(self, key: str, value: Any) -> None:
        self.details[key] = value


CaseFn = Callable[[Check, Api, Dataset], Awaitable[None]]


async def run_case(
    api: Api,
    dataset: Dataset,
    case_id: str,
    category: str,
    name: str,
    fn: CaseFn,
    *,
    intent_id: int | None = None,
) -> CaseResult:
    c = Check()
    started = time.perf_counter()
    try:
        await fn(c, api, dataset)
    except Exception as exc:  # noqa: BLE001 - recorded as a failed case, runner continues
        c.failures.append(f"unexpected {type(exc).__name__}: {str(exc)[:240]}")
    elapsed = (time.perf_counter() - started) * 1000.0
    failures = list(dict.fromkeys(c.failures))
    violations = list(dict.fromkeys(c.violations))
    return CaseResult(
        case_id=case_id,
        category=category,
        name=name,
        passed=not failures and not violations,
        assertions_failed=failures,
        constraint_violations=violations,
        tool_calls=c.tool_calls,
        turns=c.turns,
        latency_ms=elapsed,
        cost_usd=0.0,
        intent_id=intent_id,
        details=c.details,
    )
