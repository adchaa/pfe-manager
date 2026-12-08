"""Security gate: turns a measurement report into a pipeline exit code.

The gate is deliberately independent from the measurement package: it imports
nothing from ``measurement`` and only reads the JSON report, so the CI job can
run it with the runner's plain ``python3``.

Policy (action 10 / 4.7):

* ``BLOCKING`` -- a measurement whose status is not ``passed`` fails the job.
* ``REPORT_ONLY`` -- a measurement that is only reported through a warning,
  while its preconditions are not met yet.

Move an identifier from ``REPORT_ONLY`` to ``BLOCKING`` only once the
measurement is green on ``develop``, never before:

* ``SE-01`` -> history purge;
* ``SE-15`` -> container images (action 1 / 4.4);
* ``SE-29`` -> non-root containers (action 1 / 4.4).

Usage::

    python3 measurement/gate.py docs/mesures/v0/measurements.json
"""

from __future__ import annotations

import json
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

# Fails the pipeline when these measurements are not green.
BLOCKING = ("SE-14",)

# Reported only; move an ID to BLOCKING once its measurement is green.
REPORT_ONLY = ("SE-01", "SE-15", "SE-29")

MISSING_ARTIFACT = (
    "phase2-measurements artifact is missing; the security gate cannot be evaluated"
)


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


def main(argv: list[str]) -> int:
    """Return 0 when the gate passes, 1 when it fails, 2 on a usage error."""

    if len(argv) != 2:
        print("usage: python3 measurement/gate.py <measurements.json>", file=sys.stderr)
        return 2

    path = Path(argv[1])
    if not path.is_file():
        print(f"::error::{MISSING_ARTIFACT}")
        return 1

    try:
        with path.open(encoding="utf-8-sig") as handle:
            report = json.load(handle)
    except (OSError, json.JSONDecodeError) as error:
        print(f"::error::cannot read {path}: {error}")
        return 1

    if evaluate(report):
        return 1

    print("Security gate passed: " + ", ".join(BLOCKING))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))