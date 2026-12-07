"""Shared types and registration helpers for quality measurements."""

from __future__ import annotations

import os
import re
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Callable


@dataclass
class MeasurementContext:
    root: Path
    workspace: Path


@dataclass
class MeasurementResult:
    id: str
    name: str
    status: str
    value: int | float | str | dict | list | None = None
    unit: str | None = None
    target: int | float | str | dict | list | None = None
    message: str | None = None
    family: str | None = None
    tool: str | None = None
    command: str | None = None

    def to_dict(self) -> dict:
        return {key: value for key, value in asdict(self).items() if value is not None}


Measurement = Callable[[MeasurementContext], MeasurementResult]
REGISTRY: list[Measurement] = []


def measurement(check: Measurement) -> Measurement:
    """Register a check so contributors can add one function per metric."""
    REGISTRY.append(check)
    return check


def result(
    *,
    id: str,
    family: str | None = None,
    name: str,
    value: int | float | str | dict | list | None,
    unit: str | None = None,
    target: int | float | str | dict | list | None = None,
    passed: bool | None = None,
    status: str | None = None,
    message: str | None = None,
    tool: str | None = None,
    command: str | None = None,
) -> MeasurementResult:
    return MeasurementResult(
        id=id,
        family=family,
        name=name,
        value=value,
        unit=unit,
        target=target,
        status=status or ("passed" if passed else "failed"),
        message=message,
        tool=tool,
        command=command,
    )


def measure_run() -> str:
    """Nom de la campagne de mesure : docs/mesures/<MEASURE_RUN>/ (v0 par défaut).

    Lu au moment de la mesure (jamais à l'import). Seuls lettres, chiffres, '.', '_'
    et '-' sont acceptés, pour qu'aucune valeur ne sorte de docs/mesures/.
    """
    run = os.environ.get("MEASURE_RUN", "").strip() or "v0"
    return run if re.fullmatch(r"[A-Za-z0-9._-]+", run) and run not in (".", "..") else "v0"
