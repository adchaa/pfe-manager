"""Interaction-capability measurements from Interaction_Capability_Measurements.xlsx."""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path
from typing import Any

from .checks import command, compact_output
from .core import MeasurementContext, MeasurementResult, measurement, result

SCRIPT = Path(__file__).resolve().parent / "interaction_measurement.mjs"
SOURCE = "Interaction_Capability_Measurements.xlsx, feuille Measurements"


def _payload(output: str) -> dict[str, Any]:
    """Return the last JSON object printed by the Node helper.

    stderr is merged into stdout by ``command()``, and Lighthouse logs there,
    so only the last parsable single-line JSON object is trusted.
    """
    for line in reversed(output.splitlines()):
        line = line.strip()
        if not (line.startswith("{") and line.endswith("}")):
            continue
        try:
            value = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(value, dict):
            return value
    raise RuntimeError(compact_output(output) or "Le script Node n'a produit aucun JSON.")


def _run(context: MeasurementContext, mode: str) -> dict[str, Any]:
    base_url = os.environ.get("MEASUREMENT_FRONTEND_URL", "http://frontend")
    proc = command(
        ["node", str(SCRIPT), "--only", mode],
        cwd=context.root,
        timeout=300,
        env={"MEASUREMENT_BASE_URL": base_url},
    )
    if proc.returncode != 0:
        raise RuntimeError(compact_output(proc.stdout))
    return _payload(proc.stdout)


def _error_result(
    *,
    id: str,
    name: str,
    family: str,
    target: str,
    tool: str,
    command_text: str,
    error: Exception,
) -> MeasurementResult:
    return result(
        id=id,
        name=name,
        value=None,
        target=target,
        status="error",
        family=family,
        tool=tool,
        command=command_text,
        message=f"{type(error).__name__}: {error}",
    )


@measurement
def interaction_op1_lcp_each_screen(context: MeasurementContext) -> MeasurementResult:
    """OP-1: LCP of every measured screen must be <= 2500 ms."""
    try:
        value = _run(context, "op1")
    except (OSError, subprocess.TimeoutExpired, json.JSONDecodeError, RuntimeError) as error:
        return _error_result(
            id="OP-1",
            name="LCP de chaque écran principal",
            family="Capacité d’interaction / Operability",
            target="LCP ≤ 2500 ms sur chaque écran mesuré",
            tool="Playwright + PerformanceObserver",
            command_text="node measurement/interaction_measurement.mjs --only op1",
            error=error,
        )

    common = dict(
        id="OP-1",
        name="LCP de chaque écran principal",
        value=value,
        unit="milliseconds",
        target="LCP ≤ 2500 ms sur chaque écran mesuré",
        family="Capacité d’interaction / Operability",
        tool="Playwright + PerformanceObserver",
        command="node measurement/interaction_measurement.mjs --only op1",
    )
    if value.get("skipped"):
        return result(
            **common,
            status="skipped",
            message=value.get("reason") or "Prérequis d’authentification indisponible.",
        )
    return result(
        **common,
        passed=bool(value.get("passed")),
        message=(
            f"{value.get('screen_count', 0)} écran(s) mesuré(s), "
            f"LCP maximum = {value.get('max_lcp_ms')} ms. Source : {SOURCE}."
        ),
    )


@measurement
def interaction_ep2_inline_errors(context: MeasurementContext) -> MeasurementResult:
    """EP-2: every invalidated required field must have an inline error linked to it."""
    try:
        value = _run(context, "ep2")
    except (OSError, subprocess.TimeoutExpired, json.JSONDecodeError, RuntimeError) as error:
        return _error_result(
            id="EP-2",
            name="Champs requis avec erreur inline liée au champ",
            family="Capacité d’interaction / User error protection",
            target="100 % des champs invalidés avec un message inline lié par aria-describedby",
            tool="Playwright + react-hook-form",
            command_text="node measurement/interaction_measurement.mjs --only ep2",
            error=error,
        )

    common = dict(
        id="EP-2",
        name="Champs requis avec erreur inline liée au champ",
        value=value,
        unit="%",
        target="100 % des champs invalidés avec un message inline lié par aria-describedby",
        family="Capacité d’interaction / User error protection",
        tool="Playwright + react-hook-form",
        command="node measurement/interaction_measurement.mjs --only ep2",
    )
    if value.get("skipped"):
        return result(
            **common,
            status="skipped",
            message=value.get("reason") or "Prérequis d’authentification indisponible.",
        )
    return result(
        **common,
        passed=bool(value.get("passed")),
        message=(
            f"{value.get('total_linked_fields', 0)}/{value.get('total_invalid_fields', 0)} "
            f"champ(s) invalidé(s) avec message lié, sur "
            f"{value.get('attempted_forms', 0)} formulaire(s). Source : {SOURCE}."
        ),
    )


@measurement
def interaction_in1_contrast(context: MeasurementContext) -> MeasurementResult:
    """IN-1: text contrast must satisfy WCAG AA on every measured screen."""
    try:
        value = _run(context, "in1")
    except (OSError, subprocess.TimeoutExpired, json.JSONDecodeError, RuntimeError) as error:
        return _error_result(
            id="IN-1",
            name="Ratio de contraste du texte",
            family="Capacité d’interaction / Inclusivity",
            target="0 violation color-contrast ; ≥ 4.5:1 normal et ≥ 3:1 grand texte",
            tool="Playwright + axe-core",
            command_text="node measurement/interaction_measurement.mjs --only in1",
            error=error,
        )

    common = dict(
        id="IN-1",
        name="Ratio de contraste du texte",
        value=value,
        unit="contrast ratio",
        target="0 violation color-contrast ; ≥ 4.5:1 normal et ≥ 3:1 grand texte",
        family="Capacité d’interaction / Inclusivity",
        tool="Playwright + axe-core",
        command="node measurement/interaction_measurement.mjs --only in1",
    )
    if value.get("skipped"):
        return result(
            **common,
            status="skipped",
            message=value.get("reason") or "Prérequis d’authentification indisponible.",
        )
    return result(
        **common,
        passed=bool(value.get("passed")),
        message=(
            f"{value.get('violation_count', 0)} violation(s) de contraste sur "
            f"{value.get('screen_count', 0)} écran(s). Source : {SOURCE}."
        ),
    )


@measurement
def interaction_in2_lighthouse_accessibility(context: MeasurementContext) -> MeasurementResult:
    """IN-2: Lighthouse Accessibility score >= 90 on measured screens."""
    try:
        value = _run(context, "in2")
    except (OSError, subprocess.TimeoutExpired, json.JSONDecodeError, RuntimeError) as error:
        return _error_result(
            id="IN-2",
            name="Score Lighthouse Accessibility",
            family="Capacité d’interaction / Inclusivity",
            target="Score Lighthouse Accessibility ≥ 90 sur chaque écran mesuré",
            tool="Lighthouse",
            command_text="node measurement/interaction_measurement.mjs --only in2",
            error=error,
        )

    return result(
        id="IN-2",
        name="Score Lighthouse Accessibility",
        value=value,
        unit="score",
        target="Score Lighthouse Accessibility ≥ 90 sur chaque écran mesuré",
        passed=bool(value.get("passed")),
        family="Capacité d’interaction / Inclusivity",
        tool="Lighthouse",
        command="node measurement/interaction_measurement.mjs --only in2",
        message=(
            f"Score minimum = {value.get('minimum_score')} sur "
            f"{value.get('screen_count', 0)} écran(s). {value.get('scope', '')} "
            f"Source : {SOURCE}."
        ),
    )


@measurement
def interaction_in4_horizontal_overflow(context: MeasurementContext) -> MeasurementResult:
    """IN-4: no horizontal overflow at 320 px on every measured screen."""
    try:
        value = _run(context, "in4")
    except (OSError, subprocess.TimeoutExpired, json.JSONDecodeError, RuntimeError) as error:
        return _error_result(
            id="IN-4",
            name="Débordement horizontal à 320 px",
            family="Capacité d’interaction / Inclusivity",
            target="0 débordement horizontal à 320 px sur chaque écran mesuré",
            tool="Playwright",
            command_text="node measurement/interaction_measurement.mjs --only in4",
            error=error,
        )

    common = dict(
        id="IN-4",
        name="Débordement horizontal à 320 px",
        value=value,
        unit="failures",
        target="0 débordement horizontal à 320 px sur chaque écran mesuré",
        family="Capacité d’interaction / Inclusivity",
        tool="Playwright",
        command="node measurement/interaction_measurement.mjs --only in4",
    )
    if value.get("skipped"):
        return result(
            **common,
            status="skipped",
            message=value.get("reason") or "Prérequis d’authentification indisponible.",
        )
    return result(
        **common,
        passed=bool(value.get("passed")),
        message=(
            f"{value.get('overflow_count', 0)} débordement(s) sur "
            f"{value.get('screen_count', 0)} écran(s). Source : {SOURCE}."
        ),
    )


@measurement
def interaction_ac3_e2e_scenarios(context: MeasurementContext) -> MeasurementResult:
    """AC-3: read-only UI scenarios must all pass."""
    try:
        value = _run(context, "ac3")
    except (OSError, subprocess.TimeoutExpired, json.JSONDecodeError, RuntimeError) as error:
        return _error_result(
            id="AC-3",
            name="Scénarios E2E UI passants",
            family="Capacité d’interaction / Overall acceptance",
            target="100 % des scénarios E2E exécutés passent",
            tool="Playwright E2E",
            command_text="node measurement/interaction_measurement.mjs --only ac3",
            error=error,
        )

    common = dict(
        id="AC-3",
        name="Scénarios E2E UI passants",
        value=value,
        unit="%",
        target="100 % des scénarios E2E exécutés passent",
        family="Capacité d’interaction / Overall acceptance",
        tool="Playwright E2E",
        command="node measurement/interaction_measurement.mjs --only ac3",
    )
    if value.get("skipped"):
        return result(
            **common,
            status="skipped",
            message=value.get("reason") or "Prérequis d’authentification indisponible.",
        )
    return result(
        **common,
        passed=bool(value.get("passed")),
        message=(
            f"{value.get('passed_count', 0)}/{value.get('total', 0)} scénario(s) passent. "
            f"Scénarios en lecture seule (navigation, visibilité, déconnexion) ; "
            f"aucune création de données. Source : {SOURCE}."
        ),
    )