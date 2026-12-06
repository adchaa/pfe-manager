"""Run SonarQube and export the data used by the ISO 5055 measurement."""

from __future__ import annotations

import base64
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path
from typing import Any


HOST = os.environ.get("SONAR_HOST_URL", "http://sonarqube:9000").rstrip("/")
ARTIFACT = Path(os.environ.get("SONAR_ARTIFACT", "/reports/sonarqube.json"))
PROJECT_KEY = "quality-project"
TIMEOUT = 10


def request_json(
    path: str,
    *,
    token: str | None = None,
    basic: tuple[str, str] | None = None,
    form: dict[str, str] | None = None,
) -> dict[str, Any]:
    headers = {"Accept": "application/json"}
    body = None
    if token:
        headers["Authorization"] = f"Bearer {token}"
    elif basic:
        raw = f"{basic[0]}:{basic[1]}".encode()
        headers["Authorization"] = "Basic " + base64.b64encode(raw).decode()
    if form is not None:
        body = urllib.parse.urlencode(form).encode()
        headers["Content-Type"] = "application/x-www-form-urlencoded"
    req = urllib.request.Request(f"{HOST}{path}", data=body, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as response:
            return json.loads(response.read(10_000_000).decode("utf-8"))
    except urllib.error.HTTPError as error:
        detail = error.read(4000).decode("utf-8", errors="replace")
        raise RuntimeError(f"SonarQube API {path} returned HTTP {error.code}: {detail}") from error


def wait_for_server() -> None:
    deadline = time.monotonic() + 600
    while time.monotonic() < deadline:
        try:
            status = request_json("/api/system/status").get("status")
            if status == "UP":
                return
        except (OSError, ValueError, urllib.error.URLError):
            pass
        time.sleep(5)
    raise TimeoutError("SonarQube did not become ready within 10 minutes")


def paged(path: str, token: str, collection: str) -> list[dict[str, Any]]:
    values: list[dict[str, Any]] = []
    page = 1
    while True:
        separator = "&" if "?" in path else "?"
        data = request_json(f"{path}{separator}p={page}&ps=500", token=token)
        values.extend(data.get(collection, []))
        paging = data.get("paging", {})
        if page * 500 >= paging.get("total", len(values)):
            return values
        page += 1


def active_typescript_rules(token: str) -> list[dict[str, Any]]:
    raw_rules = paged("/api/rules/search?languages=ts&activation=true", token, "rules")
    standard = json.loads(
        (Path(__file__).parent / "iso5055-cwes.json").read_text(encoding="utf-8")
    )["cwes"]
    normalized: list[dict[str, Any]] = []
    for rule in raw_rules:
        standards = (rule.get("securityStandards") or {}).get("cwe", [])
        if isinstance(standards, str):
            standards = [standards]
        descriptions = " ".join(
            str(section.get("content", ""))
            for section in rule.get("descriptionSections", [])
        )
        references = [str(item) for item in standards] + [descriptions]
        cwes: set[str] = set()
        for reference in references:
            cwes.update(re.findall(r"CWE[- ]?(\d+)", reference, flags=re.I))
            cwes.update(re.findall(r"/data/definitions/(\d+)", reference, flags=re.I))
        normalized.append({
            "key": rule.get("key"),
            "iso5055_cwes": sorted(cwes & set(standard), key=int),
        })
    return normalized


def open_issues(token: str) -> list[dict[str, Any]]:
    issues = paged(
        "/api/issues/search?componentKeys=" + urllib.parse.quote(PROJECT_KEY)
        + "&additionalFields=_all",
        token,
        "issues",
    )
    return [
        {
            key: issue[key]
            for key in ("rule", "severity", "type", "component", "line")
            if issue.get(key) is not None
        }
        for issue in issues
    ]


def wait_for_analysis(token: str) -> None:
    task_file = Path("/tmp/sonar-work/report-task.txt")
    if not task_file.exists():
        raise FileNotFoundError("SonarScanner did not write report-task.txt")
    properties = dict(
        line.split("=", 1)
        for line in task_file.read_text(encoding="utf-8").splitlines()
        if "=" in line
    )
    task_id = properties.get("ceTaskId")
    if not task_id:
        raise ValueError("SonarScanner report-task.txt has no ceTaskId")
    deadline = time.monotonic() + 600
    while time.monotonic() < deadline:
        task = request_json(
            "/api/ce/task?id=" + urllib.parse.quote(task_id),
            token=token,
        ).get("task", {})
        status = task.get("status")
        if status == "SUCCESS":
            return
        if status in ("FAILED", "CANCELED"):
            raise RuntimeError(f"SonarQube analysis task ended with {status}: {task.get('errorMessage', '')}")
        time.sleep(3)
    raise TimeoutError("SonarQube analysis task did not finish within 10 minutes")


def main() -> int:
    token: str | None = None
    token_name = "iso5055-measurement-" + uuid.uuid4().hex
    try:
        wait_for_server()
        generated = request_json(
            "/api/user_tokens/generate",
            basic=("admin", "admin"),
            form={"name": token_name, "type": "USER_TOKEN"},
        )
        token = generated["token"]
        scan = subprocess.run(
            [
                "sonar-scanner",
                f"-Dsonar.projectKey={PROJECT_KEY}",
                "-Dsonar.projectName=Quality Project",
                "-Dsonar.sources=backend/src,frontend/src",
                "-Dsonar.exclusions=**/node_modules/**,**/dist/**,**/coverage/**",
                "-Dsonar.sourceEncoding=UTF-8",
                "-Dsonar.working.directory=/tmp/sonar-work",
                "-Dsonar.qualitygate.wait=false",
            ],
            cwd="/src",
            env={**os.environ, "SONAR_TOKEN": token},
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            timeout=900,
            check=False,
        )
        if scan.returncode:
            raise RuntimeError("SonarScanner failed: " + scan.stdout[-4000:])

        wait_for_analysis(token)
        rules = active_typescript_rules(token)
        issues = open_issues(token)
        ARTIFACT.parent.mkdir(parents=True, exist_ok=True)
        ARTIFACT.write_text(
            json.dumps(
                {
                    "project_key": PROJECT_KEY,
                    "language": "TypeScript",
                    "rules": rules,
                    "issues": issues,
                },
                ensure_ascii=False,
            )
            + "\n",
            encoding="utf-8",
        )
        print(f"SonarQube scan complete: {len(issues)} issues, {len(rules)} active TypeScript rules")
        return 0
    except Exception as error:
        print(f"SonarQube measurement preparation failed: {type(error).__name__}: {error}", file=sys.stderr)
        return 1
    finally:
        if token:
            try:
                request_json(
                    "/api/user_tokens/revoke",
                    token=token,
                    form={"name": token_name},
                )
            except Exception:
                pass


if __name__ == "__main__":
    raise SystemExit(main())
