"""Unit tests for the phase 5 quality gate (stdlib only)."""

from __future__ import annotations

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

from measurement import gate


def _report(*measurements: dict, **run: object) -> dict:
    items = list(measurements)
    if not any(item["id"] == "SE-14" for item in items):
        items.append(_item("SE-14", value={"high": 0, "critical": 0}))
    return {
        "schema_version": "1.0.0",
        "run": {"status": "completed", **run},
        "progress": {
            "total": len(items),
            "completed": len(items),
            "percent": 100,
            "counts": {"passed": len(items), "failed": 0, "skipped": 0, "error": 0},
        },
        "measurements": items,
    }


def _item(identifier: str, status: str = "passed", value: object = None) -> dict:
    return {
        "id": identifier,
        "name": identifier,
        "status": status,
        "value": value if value is not None else {},
    }


class GateTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory(prefix="gate-test-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def _write(self, name: str, payload: dict) -> Path:
        path = self.root / name
        path.write_text(json.dumps(payload), encoding="utf-8")
        return path

    def _run(self, current: dict, reference: dict | None = None) -> tuple[int, str]:
        current_path = self._write("current.json", current)
        args = ["gate.py", str(current_path)]
        if reference is not None:
            args += ["--reference", str(self._write("reference.json", reference))]
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            code = gate.main(args)
        return code, output.getvalue()

    def test_same_or_improved_is_green(self) -> None:
        reference = _report(_item("IN-2", value={"minimum_score": 90}), _item("SE-14", value={"high": 1}))
        same = _report(_item("IN-2", value={"minimum_score": 90}), _item("SE-14", value={"high": 1}))
        improved = _report(_item("IN-2", value={"minimum_score": 95}), _item("SE-14", value={"high": 0}))
        for current in (same, improved):
            code, output = self._run(current, reference)
            self.assertEqual(code, 0, output)
            self.assertIn("Quality gate GREEN", output)

    def test_metric_degradation_turns_red_even_when_still_passed(self) -> None:
        reference = _report(_item("IN-2", value={"minimum_score": 98}))
        current = _report(_item("IN-2", value={"minimum_score": 91}))
        code, output = self._run(current, reference)
        self.assertEqual(code, 1)
        self.assertIn("::error::IN-2 degraded", output)
        self.assertIn("Quality gate RED", output)

    def test_status_degradation_turns_red(self) -> None:
        reference = _report(_item("WEB-01"))
        current = _report(_item("WEB-01", status="failed"))
        code, output = self._run(current, reference)
        self.assertEqual(code, 1)
        self.assertIn("::error::WEB-01 degraded", output)

    def test_missing_measurement_turns_red(self) -> None:
        reference = _report(_item("STACK-01"))
        current = _report(_item("OTHER-01"))
        code, output = self._run(current, reference)
        self.assertEqual(code, 1)
        self.assertIn("::error::STACK-01 degraded", output)

    def test_new_measurement_is_green(self) -> None:
        reference = _report(_item("STACK-01"))
        current = _report(_item("STACK-01"), _item("NEW-01", value={"count": 3}))
        code, output = self._run(current, reference)
        self.assertEqual(code, 0, output)
        self.assertIn("1 new", output)

    def test_skipped_current_measurement_is_not_a_regression(self) -> None:
        reference = _report(_item("IN-2", value={"minimum_score": 95}))
        current = _report(
            _item("IN-2", status="skipped", value={"reason": "missing test credentials"})
        )
        code, output = self._run(current, reference)
        self.assertEqual(code, 0, output)
        self.assertIn("Quality gate GREEN", output)
        self.assertIn("1 skipped", output)

    def test_skipped_reference_measurement_is_ignored(self) -> None:
        reference = _report(_item("IN-2", status="skipped"))
        current = _report(_item("IN-2", value={"minimum_score": 93}))
        code, output = self._run(current, reference)
        self.assertEqual(code, 0, output)
        self.assertIn("1 new", output)

    def test_noise_tolerance_absorbs_small_metric_drift(self) -> None:
        reference = _report(_item("IN-2", value={"minimum_score": 95}))
        within = _report(_item("IN-2", value={"minimum_score": 92}))
        code, output = self._run(within, reference)
        self.assertEqual(code, 0, output)
        beyond = _report(_item("IN-2", value={"minimum_score": 89}))
        code, output = self._run(beyond, reference)
        self.assertEqual(code, 1, output)
        self.assertIn("::error::IN-2 degraded", output)

    def test_history_uses_best_value_of_each_metric(self) -> None:
        history = self.root / "history"
        (history / "old").mkdir(parents=True)
        (history / "best").mkdir(parents=True)
        (history / "old" / "measurements.json").write_text(
            json.dumps(_report(_item("IN-2", value={"minimum_score": 90}))), encoding="utf-8"
        )
        (history / "best" / "measurements.json").write_text(
            json.dumps(_report(_item("IN-2", value={"minimum_score": 95}))), encoding="utf-8"
        )
        current_path = self._write(
            "current.json", _report(_item("IN-2", value={"minimum_score": 88}))
        )
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            code = gate.main(["gate.py", str(current_path), "--history", str(history)])
        self.assertEqual(code, 1)
        self.assertIn("minimum_score 95 -> 88", output.getvalue())


if __name__ == "__main__":
    unittest.main()
