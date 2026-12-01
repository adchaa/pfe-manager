"""Usability measurements AR-1, OP-2, EP-1, UE-1, IN-3, UA-1, SD-1.

Second batch of Interaction_Capability_Measurements.xlsx entries. The Node
helper is ``usability_measurement.mjs``; it reuses the Playwright image already
installed for the interaction checks, so no extra dependency is required.
"""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path
from typing import Any

from .checks import command, compact_output
from .core import MeasurementContext, MeasurementResult, measurement, result

SCRIPT = Path(__file__).resolve().parent / "usability_measurement.mjs"
SOURCE = "Interaction_Capability_Measurements.xlsx, feuille Measurements"
FAMILY = "Capacité d’utilisation"
DATA_NOTE = (
    "Le résultat dépend du jeu de données présent dans la base au moment de la mesure."
)


def _payload(output: str) -> dict[str, Any]:
    """Return the last JSON object printed by the Node helper."""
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


def _measure(
    context: MeasurementContext,
    *,
    mode: str,
    id: str,
    name: str,
    family: str,
    target: str,
    tool: str,
    unit: str,
    message,
) -> MeasurementResult:
    """Run one mode and turn it into a MeasurementResult.

    ``message`` receives the parsed payload and returns the human-readable
    caveat stored in the report.
    """
    command_text = f"node measurement/usability_measurement.mjs --only {mode}"
    try:
        value = _run(context, mode)
    except (OSError, subprocess.TimeoutExpired, json.JSONDecodeError, RuntimeError) as error:
        return _error_result(
            id=id,
            name=name,
            family=family,
            target=target,
            tool=tool,
            command_text=command_text,
            error=error,
        )

    common = dict(
        id=id,
        name=name,
        value=value,
        unit=unit,
        target=target,
        family=family,
        tool=tool,
        command=command_text,
    )
    if value.get("skipped"):
        return result(
            **common,
            status="skipped",
            message=value.get("reason") or "Prérequis indisponible.",
        )
    return result(
        **common,
        passed=bool(value.get("passed")),
        message=message(value),
    )


@measurement
def usability_ar1_vocabulary(context: MeasurementContext) -> MeasurementResult:
    """AR-1: UI labels use the specification vocabulary and the four status names."""
    return _measure(
        context,
        mode="ar1",
        id="AR-1",
        name="Vocabulaire de l’interface aligné sur le cahier",
        family=f"{FAMILY} / Appropriateness recognizability",
        target="100 % des 7 termes du cahier et 4/4 statuts affichés",
        tool="Playwright",
        unit="%",
        message=lambda value: (
            f"{value.get('matched', 0)}/{value.get('evaluated', 0)} libellé(s) conforme(s) "
            f"au vocabulaire du cahier. {value.get('language_note', '')} {DATA_NOTE} Source : {SOURCE}."
        ),
    )


@measurement
def usability_op2_status_interactions(context: MeasurementContext) -> MeasurementResult:
    """OP-2: changing a task status must cost at most two interactions."""
    return _measure(
        context,
        mode="op2",
        id="OP-2",
        name="Interactions pour changer le statut d’une tâche",
        family=f"{FAMILY} / Operability",
        target="≤ 2 interactions pour changer le statut d’une tâche",
        tool="Playwright",
        unit="interactions",
        message=lambda value: (
            f"{value.get('steps')} interaction(s) pour passer de "
            f"« {value.get('current_status')} » à un autre statut "
            f"({value.get('option_count', 0)} statuts proposés). "
            f"{value.get('method', '')} {DATA_NOTE} Source : {SOURCE}."
        ),
    )


@measurement
def usability_ep1_role_permissions(context: MeasurementContext) -> MeasurementResult:
    """EP-1: actions forbidden for a role are hidden or disabled."""
    return _measure(
        context,
        mode="ep1",
        id="EP-1",
        name="Actions interdites par rôle masquées ou désactivées",
        family=f"{FAMILY} / User error protection",
        target="100 % des cas rôle × écran conformes (création réservée à l’étudiant, validation sur Done uniquement)",
        tool="Playwright",
        unit="%",
        message=lambda value: (
            f"{value.get('passed_cases', 0)}/{value.get('attempted_cases', 0)} cas conformes "
            f"sur {value.get('accounts_tested', 0)} compte(s) de test. {DATA_NOTE} Source : {SOURCE}."
        ),
    )


@measurement
def usability_ue1_write_confirmation(context: MeasurementContext) -> MeasurementResult:
    """UE-1: every write action gives a visible confirmation."""
    return _measure(
        context,
        mode="ue1",
        id="UE-1",
        name="Confirmation visible après une action d’écriture",
        family=f"{FAMILY} / User engagement",
        target="100 % des actions d’écriture avec confirmation visible",
        tool="Playwright",
        unit="%",
        message=lambda value: (
            f"{value.get('confirmed_actions', 0)}/{value.get('attempted_actions', 0)} "
            f"action(s) d’écriture confirmée(s) visiblement. "
            f"La réunion de test est supprimée en fin de mesure. {DATA_NOTE} Source : {SOURCE}."
        ),
    )


@measurement
def usability_in3_status_not_colour_only(context: MeasurementContext) -> MeasurementResult:
    """IN-3: the four task statuses are shown by text or icon, not colour alone."""
    return _measure(
        context,
        mode="in3",
        id="IN-3",
        name="Statuts affichés par texte ou icône, pas par la couleur seule",
        family=f"{FAMILY} / Inclusivity",
        target="4/4 statuts affichés par texte ou icône",
        tool="Playwright",
        unit="statuses",
        message=lambda value: (
            f"{value.get('status_count', 0)}/4 statut(s) affichés en texte sur "
            f"{value.get('card_count', 0)} carte(s). Seuls les écrans de l’interface sont "
            f"couverts ; les rapports HTML ne sont pas inspectés. {DATA_NOTE} Source : {SOURCE}."
        ),
    )


@measurement
def usability_ua1_help_text(context: MeasurementContext) -> MeasurementResult:
    """UA-1: non-obvious terms have a tooltip or helper text."""
    return _measure(
        context,
        mode="ua1",
        id="UA-1",
        name="Termes non évidents expliqués par tooltip ou aide",
        family=f"{FAMILY} / User assistance",
        target="100 % des 5 termes non évidents expliqués (tooltip, aria-describedby ou aide)",
        tool="Playwright",
        unit="%",
        message=lambda value: (
            f"{value.get('explained_terms', 0)}/{value.get('attempted_terms', 0)} "
            f"terme(s) non évident(s) expliqué(s). {DATA_NOTE} Source : {SOURCE}."
        ),
    )


@measurement
def usability_sd1_task_card_fields(context: MeasurementContext) -> MeasurementResult:
    """SD-1: task card shows status, validation badge and last update as text."""
    return _measure(
        context,
        mode="sd1",
        id="SD-1",
        name="Carte de tâche autodescriptive (statut, validation, mise à jour)",
        family=f"{FAMILY} / Self-descriptiveness",
        target="100 % des champs statut, badge de validation et dernière mise à jour affichés en texte",
        tool="Playwright",
        unit="%",
        message=lambda value: (
            f"{value.get('fields_present', 0)}/{value.get('fields_evaluated', 0)} champ(s) "
            f"présent(s) sur {value.get('card_count', 0)} carte(s). {DATA_NOTE} Source : {SOURCE}."
        ),
    )
