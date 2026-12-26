"""Quality gate: turns a measurement report into a pipeline exit code.

The gate is deliberately independent from the measurement package: it imports
nothing from ``measurement`` and only reads JSON reports, so the CI job can
run it with the runner's plain ``python3``.

Phase 5 (Control) policy:

* Security controls -- ``BLOCKING`` measurements must be ``passed``;
  ``REPORT_ONLY`` controls are surfaced as warnings until their preconditions
  are met.
* Regression gate -- the freshly computed report is compared with the best
  result already recorded for every measurement (all historical reports under
  ``docs/mesures/*/measurements.json`` by default, or an explicit
  ``--reference`` report). A measurement degrades when its status gets worse
  or when one of its quality metrics moves in the negative direction. Any
  degradation fails the pipeline (red); staying the same or improving keeps
  it green. New measurements without a reference are reported as ``new``.
  ``skipped`` measurements are prerequisite gaps, not regressions, and are
  excluded from the comparison. Metrics whose value is environment-dependent
  carry an explicit noise tolerance in ``METRIC_SPECS``.

Usage::

    python3 measurement/gate.py docs/mesures/v0/measurements.json
    python3 measurement/gate.py current.json --reference docs/mesures/v0/measurements.json
    python3 measurement/gate.py current.json --history docs/mesures
"""

from __future__ import annotations

import json
import math
import sys
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

# Fails the pipeline when these measurements are not green.
BLOCKING = ("SE-14",)

# Reported only; move an ID to BLOCKING once its measurement is green.
REPORT_ONLY = ("SE-01", "SE-15", "SE-29")

MISSING_ARTIFACT = (
    "phase2-measurements artifact is missing; the security gate cannot be evaluated"
)

USAGE = (
    "usage: python3 measurement/gate.py <measurements.json> "
    "[--reference <best.json>] [--history <dir>]\n"
)

# ``failed`` and ``skipped`` are both "not passed": moving between them is not
# an improvement, while reaching ``passed`` is. ``error`` is strictly worse.
STATUS_RANK = {
    "error": 0,
    "pending": 0,
    "running": 0,
    "failed": 1,
    "skipped": 1,
    "passed": 2,
}


@dataclass(frozen=True)
class MetricRule:
    """A numeric or boolean quality indicator extracted from a measurement.

    ``tolerance`` absorbs run-to-run noise (timings, scanner feeds, Lighthouse
    scores) so only a meaningful move in the negative direction counts as a
    regression.
    """

    path: str
    higher_is_better: bool
    tolerance: float = 0.0


# Per-measurement quality indicators. Measurements not listed here fall back to
# a generic scalar extractor, but every built-in measurement is explicit so
# evidence volume (line counts, dates, cleanup counters) is never mistaken for
# a quality change.
METRIC_SPECS: dict[str, tuple[MetricRule, ...]] = {
    "STACK-01": (),
    "SE-14": (
        MetricRule("high", False),
        MetricRule("critical", False),
    ),
    "SE-01": (MetricRule("finding_count", False),),
    "WEB-01": (
        MetricRule("journey.passed", True),
        MetricRule("accessibility.serious_critical_violations", False),
        MetricRule("responsive.horizontal_overflow_320px", False),
        MetricRule("performance.lcp_ms", False, 500.0),
    ),
    # CODE-01 is a size snapshot with a range target, not a monotonic metric.
    "CODE-01": (),
    "CODE-02": (
        MetricRule("open_sonar_issues", False),
        MetricRule("issues_with_iso5055_cwe", False),
        MetricRule("density_per_kloc.Security", False),
        MetricRule("density_per_kloc.Reliability", False),
        MetricRule("density_per_kloc.Performance Efficiency", False),
        MetricRule("density_per_kloc.Maintainability", False),
    ),
    "SE-06": (
        MetricRule("nosniff", True),
        MetricRule("csp", True),
    ),
    "SE-21": (MetricRule("unprotected_count", False),),
    # DORA-01 mixes git-history volumes with quality levels; its status is the
    # comparable signal and history length must not count as a regression.
    "DORA-01": (),
    "OP-1": (MetricRule("max_lcp_ms", False, 500.0),),
    "EP-2": (MetricRule("percent", True),),
    "IN-1": (MetricRule("violation_count", False),),
    "IN-2": (MetricRule("minimum_score", True, 5.0),),
    "IN-4": (MetricRule("overflow_count", False),),
    "AC-3": (MetricRule("percent", True),),
    "AR-1": (MetricRule("percent", True),),
    "OP-2": (MetricRule("steps", False),),
    "EP-1": (MetricRule("percent", True),),
    "UE-1": (MetricRule("percent", True),),
    "IN-3": (),
    "UA-1": (MetricRule("percent", True),),
    "SD-1": (MetricRule("percent", True),),
    "SE-02": (MetricRule("finding_count", False),),
    "SE-04": (),
    "SE-09": (MetricRule("len:leaked_probes", False),),
    "SE-12": (),
    "SE-16": (),
    "SE-17": (MetricRule("percent", True),),
    "SE-23": (),
    "SE-24": (),
    "SE-25": (),
    "SE-31": (MetricRule("held_open_seconds", False, 10.0),),
    "SE-34": (MetricRule("finding_count", False),),
    "SE-03": (MetricRule("finding_count", False),),
    "SE-05": (
        MetricRule("secure", True),
        MetricRule("http_only", True),
    ),
    "SE-08": (),
    "SE-11": (MetricRule("len:accepted", False),),
    "SE-13": (),
    "SE-18": (MetricRule("cost", True),),
    "SE-22": (),
    "SE-26": (),
    "SE-32": (),
    "SE-33": (),
    "SE-35": (),
    "SE-07": (),
    "SE-10": (),
    "SE-19": (),
    "SE-20": (MetricRule("raw_payload_present", False),),
    "SE-27": (MetricRule("rate_limited", True),),
    "SE-28": (MetricRule("lock_signal", True),),
    "SE-29": (MetricRule("flagged_error_or_high", False, 5.0),),
    # Trivy's vulnerability feed changes daily; allow minor feed drift while
    # still catching a large jump in HIGH/CRITICAL findings.
    "SE-15": (MetricRule("high_or_critical", False, 50.0),),
    "SE-30": (
        MetricRule("high", False, 2.0),
        MetricRule("medium", False, 2.0),
    ),
}

GENERIC_SKIP_KEYS = {
    "cleanup",
    "artifact",
    "project_key",
    "language",
    "mode",
    "payload",
    "statuses",
    "routes",
    "headers_present",
    "local_storage_keys",
    "session_storage_keys",
    "options",
    "screens",
    "forms",
    "scenarios",
    "cards",
    "accounts",
    "actions",
    "findings",
    "scanned_artifacts",
    "ci_workflow_files",
    "attributes",
}

LOWER_IS_BETTER_MARKERS = (
    "fail",
    "error",
    "missing",
    "leak",
    "overflow",
    "violation",
    "finding",
    "vulnerab",
    "bug",
    "smell",
    "debt",
    "issue",
    "warning",
    "unprotected",
    "exposed",
    "step",
    "latency",
    "duration",
    "time",
    "_ms",
    "bytes",
    "critical",
    "high",
    "medium",
    "crash",
    "throw",
    "attempt",
)

HIGHER_IS_BETTER_MARKERS = (
    "score",
    "percent",
    "coverage",
    "passed",
    "success",
    "confirmed",
    "explained",
    "validated",
    "matched",
    "secure",
    "http_only",
    "rate_limited",
    "lock_signal",
    "cost",
    "bcrypt",
    "rejected",
    "refused",
    "nosniff",
    "csp",
    "available",
    "ready",
    "visible",
    "labeled",
    "complete",
    "authenticated",
)


def _rank(status: Any) -> int:
    return STATUS_RANK.get(str(status or ""), 1)


def _lookup(value: Any, path: str) -> Any:
    if path.startswith("len:"):
        target = _lookup(value, path[4:])
        if isinstance(target, (list, dict, tuple, set)):
            return len(target)
        return None
    current = value
    for part in path.split("."):
        if isinstance(current, dict) and part in current:
            current = current[part]
        else:
            return None
    return current


def _is_number(value: Any) -> bool:
    return isinstance(value, (bool, int, float)) and not (
        isinstance(value, float) and math.isnan(value)
    )


def _direction_from_target(target: str) -> bool | None:
    text = target.lower()
    if any(token in text for token in ("≤", "<=", "max", "lower", "at most")):
        return False
    if any(token in text for token in ("≥", ">=", "min", "higher", "at least", "score")):
        return True
    if "0 " in text or text.strip() in ("0", "0.0"):
        return False
    if "%" in text:
        return True
    return None


def _generic_metrics(value: Any, target: str) -> dict[str, tuple[Any, bool, float]]:
    """Fallback for measurements added after the explicit specs."""

    metrics: dict[str, tuple[Any, bool, float]] = {}

    def visit(node: Any, prefix: str) -> None:
        if isinstance(node, dict):
            for key, child in node.items():
                if key.lower() in GENERIC_SKIP_KEYS:
                    continue
                path = f"{prefix}.{key}" if prefix else key
                visit(child, path)
            return
        if isinstance(node, list) or not _is_number(node):
            return
        if not prefix:
            path, key = "value", "value"
        else:
            path, key = prefix, prefix.rsplit(".", 1)[-1]
        lower_key = key.lower()
        if any(marker in lower_key for marker in ("fail", "error")):
            higher = False
        elif any(marker in lower_key for marker in HIGHER_IS_BETTER_MARKERS):
            higher = True
        elif any(marker in lower_key for marker in LOWER_IS_BETTER_MARKERS):
            higher = False
        elif isinstance(node, bool):
            inferred = _direction_from_target(target)
            higher = inferred if inferred is not None else True
        else:
            inferred = _direction_from_target(target)
            higher = inferred if inferred is not None else False
        metrics[path] = (node, higher, 0.0)

    visit(value, "")
    return metrics


def extract_metrics(measurement: dict[str, Any]) -> dict[str, tuple[Any, bool, float]]:
    identifier = str(measurement.get("id") or "")
    value = measurement.get("value")
    if identifier in METRIC_SPECS:
        extracted: dict[str, tuple[Any, bool, float]] = {}
        for rule in METRIC_SPECS[identifier]:
            actual = _lookup(value, rule.path)
            if _is_number(actual):
                extracted[rule.path] = (
                    actual,
                    rule.higher_is_better,
                    rule.tolerance,
                )
        return extracted
    return _generic_metrics(value, str(measurement.get("target") or ""))


def _compare_metric(
    current: Any,
    reference: Any,
    higher_is_better: bool,
    tolerance: float = 0.0,
) -> str:
    if isinstance(current, bool) or isinstance(reference, bool):
        current_value = int(bool(current))
        reference_value = int(bool(reference))
        absolute_tolerance = 0.0
    else:
        current_value = float(current)
        reference_value = float(reference)
        absolute_tolerance = max(float(tolerance), 0.0)
    if math.isclose(
        current_value,
        reference_value,
        rel_tol=1e-9,
        abs_tol=max(absolute_tolerance, 1e-9),
    ):
        return "same"
    better = current_value > reference_value if higher_is_better else current_value < reference_value
    return "improved" if better else "degraded"


@dataclass
class ReferenceState:
    status: str
    name: str
    metrics: dict[str, tuple[Any, bool, float]] = field(default_factory=dict)


@dataclass
class Comparison:
    id: str
    name: str
    verdict: str  # degraded, improved, same, new, skipped
    best_status: str | None = None
    current_status: str | None = None
    details: list[str] = field(default_factory=list)


def build_reference(
    reports: Sequence[dict[str, Any]],
) -> dict[str, ReferenceState]:
    """Keep the best status and best value of every metric across reports."""
    states: dict[str, ReferenceState] = {}
    for report in reports:
        for item in report.get("measurements", []) or []:
            if not isinstance(item, dict):
                continue
            identifier = item.get("id")
            if not isinstance(identifier, str) or not identifier:
                continue
            status = str(item.get("status") or "error")
            # A skipped measurement has no evidence to preserve; comparing a
            # later run against a missing prerequisite would be misleading.
            if status == "skipped":
                continue
            name = str(item.get("name") or identifier)
            state = states.get(identifier)
            if state is None:
                state = ReferenceState(status=status, name=name)
                states[identifier] = state
            elif _rank(status) > _rank(state.status):
                state.status = status
                state.name = name
            for path, (value, higher, tolerance) in extract_metrics(item).items():
                previous = state.metrics.get(path)
                if (
                    previous is None
                    or _compare_metric(
                        value, previous[0], higher, max(tolerance, previous[2])
                    )
                    == "improved"
                ):
                    state.metrics[path] = (value, higher, tolerance)
    return states


def compare_to_best(
    current: dict[str, Any],
    references: Sequence[dict[str, Any]],
) -> list[Comparison]:
    """Compare *current* with the best values found in *references*."""
    reference_states = build_reference(references)
    current_items = {
        item["id"]: item
        for item in current.get("measurements", []) or []
        if isinstance(item, dict) and isinstance(item.get("id"), str)
    }
    comparisons: list[Comparison] = []

    for identifier in sorted(reference_states):
        reference = reference_states[identifier]
        item = current_items.get(identifier)
        if item is None:
            comparisons.append(
                Comparison(
                    id=identifier,
                    name=reference.name,
                    verdict="degraded",
                    best_status=reference.status,
                    details=[f"measurement missing (best status {reference.status})"],
                )
            )
            continue

        status = str(item.get("status") or "error")
        if status == "skipped":
            comparisons.append(
                Comparison(
                    id=identifier,
                    name=str(item.get("name") or reference.name),
                    verdict="skipped",
                    best_status=reference.status,
                    current_status=status,
                    details=["prerequisite unavailable; not compared"],
                )
            )
            continue

        details: list[str] = []
        degraded = False
        improved = False

        if _rank(status) < _rank(reference.status):
            degraded = True
            details.append(f"status {reference.status} -> {status}")
        elif _rank(status) > _rank(reference.status):
            improved = True
            details.append(f"status {reference.status} -> {status}")

        current_metrics = extract_metrics(item)
        for path in sorted(reference.metrics):
            best_value, higher, tolerance = reference.metrics[path]
            if path not in current_metrics:
                degraded = True
                direction = "higher" if higher else "lower"
                details.append(f"{path} missing (best {best_value}, {direction} is better)")
                continue
            current_value = current_metrics[path][0]
            outcome = _compare_metric(current_value, best_value, higher, tolerance)
            if outcome == "degraded":
                degraded = True
                details.append(f"{path} {best_value} -> {current_value} (worse)")
            elif outcome == "improved":
                improved = True
                details.append(f"{path} {best_value} -> {current_value} (better)")

        verdict = "degraded" if degraded else ("improved" if improved else "same")
        comparisons.append(
            Comparison(
                id=identifier,
                name=str(item.get("name") or reference.name),
                verdict=verdict,
                best_status=reference.status,
                current_status=status,
                details=details,
            )
        )

    for identifier in sorted(set(current_items) - set(reference_states)):
        item = current_items[identifier]
        status = str(item.get("status") or "error")
        if status == "skipped":
            comparisons.append(
                Comparison(
                    id=identifier,
                    name=str(item.get("name") or identifier),
                    verdict="skipped",
                    current_status=status,
                    details=["prerequisite unavailable; not compared"],
                )
            )
        else:
            comparisons.append(
                Comparison(
                    id=identifier,
                    name=str(item.get("name") or identifier),
                    verdict="new",
                    current_status=status,
                    details=["no previous measurement for this id"],
                )
            )

    return comparisons


def evaluate(
    report: dict[str, Any],
    blocking: Sequence[str] = BLOCKING,
    report_only: Sequence[str] = REPORT_ONLY,
) -> list[str]:
    """Print the GitHub annotations for *report* and return the blocking failures."""

    statuses = {item["id"]: item for item in report.get("measurements", [])}
    failures: list[str] = []

    for identifier in blocking:
        item = statuses.get(identifier)
        if item is None:
            print(f"::error::{identifier} is missing from the report")
            failures.append(identifier)
        elif item.get("status") != "passed":
            print(f"::error::{identifier} {item['status']}: {item.get('name')}")
            failures.append(identifier)

    for identifier in report_only:
        item = statuses.get(identifier)
        if item is None:
            print(f"::warning::{identifier} is missing from the report")
        elif item.get("status") != "passed":
            print(
                f"::warning::{identifier} {item['status']} (report only): "
                f"{item.get('name')}"
            )

    return failures


def _load_report(path: Path) -> dict[str, Any]:
    with path.open(encoding="utf-8-sig") as handle:
        report = json.load(handle)
    if not isinstance(report, dict) or not isinstance(report.get("measurements"), list):
        raise ValueError("report must contain a 'measurements' list")
    return report


def _history_reports(
    current_path: Path,
    history: Path | None,
) -> list[tuple[Path, dict[str, Any]]]:
    """Load every previous report; the current report is never its own reference."""
    current_resolved = current_path.resolve()
    if history is not None:
        roots = [history]
    else:
        roots = [Path.cwd() / "docs" / "mesures"]
        repo_docs = Path(__file__).resolve().parent.parent / "docs" / "mesures"
        if repo_docs not in roots:
            roots.append(repo_docs)

    candidates: list[Path] = []
    for root in roots:
        if root.is_file():
            candidates.append(root)
        elif root.is_dir():
            candidates.extend(sorted(root.rglob("measurements.json")))
    loaded: list[tuple[Path, dict[str, Any]]] = []
    seen: set[Path] = set()
    for path in candidates:
        resolved = path.resolve()
        if resolved in seen or resolved == current_resolved:
            continue
        seen.add(resolved)
        try:
            loaded.append((resolved, _load_report(resolved)))
        except (OSError, ValueError, json.JSONDecodeError) as error:
            print(f"::warning::cannot read reference report {path}: {error}")
    return loaded


def _parse_args(argv: Sequence[str]) -> tuple[Path, Path | None, Path | None] | None:
    positional: list[str] = []
    reference: Path | None = None
    history: Path | None = None
    index = 1
    while index < len(argv):
        argument = argv[index]
        if argument in ("-h", "--help"):
            print(USAGE, end="")
            return None
        if argument in ("--reference", "-r", "--history"):
            index += 1
            if index >= len(argv):
                raise ValueError(f"{argument} expects a path")
            target = Path(argv[index])
            if argument == "--history":
                history = target
            else:
                reference = target
        elif argument.startswith("-"):
            raise ValueError(f"unknown option {argument}")
        else:
            positional.append(argument)
        index += 1
    if len(positional) != 1:
        raise ValueError("exactly one measurement report is required")
    return Path(positional[0]), reference, history


def main(argv: list[str]) -> int:
    """Return 0 when the gate is green, 1 when red, 2 on a usage error."""

    try:
        parsed = _parse_args(argv)
    except ValueError as error:
        print(USAGE, file=sys.stderr, end="")
        print(f"error: {error}", file=sys.stderr)
        return 2
    if parsed is None:
        return 0
    path, reference_path, history = parsed

    if not path.is_file():
        print(f"::error::{MISSING_ARTIFACT}")
        return 1

    try:
        report = _load_report(path)
    except (OSError, json.JSONDecodeError, ValueError) as error:
        print(f"::error::cannot read {path}: {error}")
        return 1

    failures = evaluate(report)
    if not failures:
        print("Security gate passed: " + ", ".join(BLOCKING))

    references: list[tuple[Path, dict[str, Any]]] = []
    if reference_path is not None:
        try:
            references = [(reference_path, _load_report(reference_path))]
        except (OSError, json.JSONDecodeError, ValueError) as error:
            print(f"::error::cannot read reference {reference_path}: {error}")
            return 1
    else:
        references = _history_reports(path, history)

    if not references:
        print(
            "::warning::no previous measurement found; regression comparison skipped "
            "(use --reference <measurements.json>)"
        )
        if failures:
            print(f"Quality gate RED: {len(set(failures))} blocking failure(s)")
            return 1
        print("Quality gate GREEN: no blocking failure (no reference to compare)")
        return 0

    comparisons = compare_to_best(report, [item for _, item in references])
    degraded = [item for item in comparisons if item.verdict == "degraded"]
    improved = [item for item in comparisons if item.verdict == "improved"]
    same = [item for item in comparisons if item.verdict == "same"]
    new = [item for item in comparisons if item.verdict == "new"]
    skipped = [item for item in comparisons if item.verdict == "skipped"]

    for item in degraded:
        print(
            f"::error::{item.id} degraded from best measurement: "
            + "; ".join(item.details)
        )
    for item in improved:
        print(f"::notice::{item.id} improved: " + "; ".join(item.details))

    reference_names = ", ".join(str(path) for path, _ in references)
    red_ids = sorted(set(failures) | {item.id for item in degraded})
    if red_ids:
        print(
            f"Quality gate RED: {len(red_ids)} failing control(s) "
            f"({', '.join(red_ids)}); compared against {reference_names}"
        )
        return 1

    print(
        "Quality gate GREEN: "
        f"{len(improved)} improved, {len(same)} unchanged, {len(new)} new, "
        f"0 degraded, {len(skipped)} skipped; compared against {reference_names}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
