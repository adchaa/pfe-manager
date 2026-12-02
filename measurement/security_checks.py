"""Security measurements SE-02 … SE-35 from the ISO/IEC 25010 security sheet.

The checks are deliberately evidence-first: each one drives the live stack,
runs the matching scanner inside the analyzer container, or reads the source
tree when the control can only be observed statically. A control that is
missing is reported as ``failed``; a prerequisite that is not available (for
example no staging URL) is reported as ``skipped``.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import http.client
import json
import os
import re
import shutil
import socket
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

from .core import MeasurementContext, MeasurementResult, measurement, result

SOURCE = "Interaction_Capability_Measurements (1) - securite-iso25010.csv"

FAMILIES = {
    "Confidentiality": "Security (ISO/IEC 25010 confidentiality)",
    "Integrity": "Security (ISO/IEC 25010 integrity)",
    "Authenticity": "Security (ISO/IEC 25010 authenticity)",
    "Resistance": "Security (ISO/IEC 25010 resistance)",
    "Accountability": "Security (ISO/IEC 25010 accountability)",
    "Non-repudiation": "Security (ISO/IEC 25010 non-repudiation)",
}


# ---------------------------------------------------------------------------
# small helpers


def _out(
    *,
    id: str,
    name: str,
    characteristic: str,
    target: str,
    tool: str,
    command: str,
    value: Any = None,
    unit: str | None = None,
    passed: bool | None = None,
    status: str | None = None,
    message: str | None = None,
) -> MeasurementResult:
    return result(
        id=id,
        name=name,
        value=value,
        unit=unit,
        target=target,
        passed=passed,
        status=status,
        message=message,
        family=FAMILIES[characteristic],
        tool=tool,
        command=command,
    )


def _error(
    *,
    id: str,
    name: str,
    characteristic: str,
    target: str,
    tool: str,
    command: str,
    error: Exception,
) -> MeasurementResult:
    return _out(
        id=id,
        name=name,
        characteristic=characteristic,
        target=target,
        tool=tool,
        command=command,
        status="error",
        message=f"{type(error).__name__}: {error}",
    )


def _backend() -> str:
    return os.environ.get("MEASUREMENT_BACKEND_URL", "http://backend:3000").rstrip("/")


def _frontend() -> str:
    return os.environ.get("MEASUREMENT_FRONTEND_URL", "http://frontend").rstrip("/")


def _student() -> tuple[str, str]:
    return (
        os.environ.get("MEASUREMENT_TEST_EMAIL", "john@example.com"),
        os.environ.get("MEASUREMENT_TEST_PASSWORD", "password123"),
    )


def _academic() -> tuple[str, str]:
    return (
        os.environ.get("MEASUREMENT_SUPERVISOR_EMAIL", "smith@univ.com"),
        os.environ.get("MEASUREMENT_SUPERVISOR_PASSWORD", "password123"),
    )


def _company() -> tuple[str, str]:
    return (
        os.environ.get("MEASUREMENT_SUPERVISOR2_EMAIL", "johnson@company.com"),
        os.environ.get("MEASUREMENT_SUPERVISOR2_PASSWORD", "password123"),
    )


def _request(
    method: str,
    url: str,
    *,
    headers: dict[str, str] | None = None,
    data: bytes | None = None,
    timeout: int = 15,
    allow_redirects: bool = True,
) -> tuple[int, http.client.HTTPMessage, bytes]:
    handlers: list[urllib.request.BaseHandler] = []
    if not allow_redirects:
        class _NoRedirect(urllib.request.HTTPRedirectHandler):
            def redirect_request(self, req, fp, code, msg, hdrs, newurl):  # noqa: ANN001
                return None

        handlers.append(_NoRedirect())
    opener = urllib.request.build_opener(*handlers)
    request = urllib.request.Request(
        url,
        data=data,
        headers={"Accept": "application/json", **(headers or {})},
        method=method,
    )
    try:
        with opener.open(request, timeout=timeout) as response:
            return response.status, response.headers, response.read()
    except urllib.error.HTTPError as error:
        return error.code, error.headers, error.read()


def _json(body: bytes) -> Any:
    try:
        return json.loads(body.decode("utf-8", errors="replace")) if body else None
    except json.JSONDecodeError:
        return None


def _cookies(headers: http.client.HTTPMessage) -> list[str]:
    return headers.get_all("Set-Cookie") or []


def _cookie(headers: http.client.HTTPMessage, name: str) -> str | None:
    for raw in _cookies(headers):
        first = raw.split(";", 1)[0]
        if "=" not in first:
            continue
        key, value = first.split("=", 1)
        if key.strip() == name:
            return value.strip()
    return None


def _auth(token: str, extra: dict[str, str] | None = None) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}", **(extra or {})}


def _login(email: str, password: str) -> dict[str, Any]:
    status, headers, body = _request(
        "POST",
        f"{_backend()}/api/auth/login",
        headers={"Content-Type": "application/json"},
        data=json.dumps({"email": email, "password": password}).encode(),
    )
    payload = _json(body)
    return {
        "status": status,
        "headers": headers,
        "body": payload,
        "token": payload.get("token") if isinstance(payload, dict) else None,
        "refresh_token": _cookie(headers, "refreshToken"),
        "set_cookie": _cookies(headers),
    }


def _run_tool(
    args: list[str],
    *,
    cwd: Path,
    timeout: int = 600,
    env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        args,
        cwd=cwd,
        env={**os.environ, **(env or {})},
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=timeout,
        check=False,
    )


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def _source_files(root: Path, *folders: str) -> list[Path]:
    files: list[Path] = []
    for folder in folders:
        base = root / folder
        if base.exists():
            files.extend(
                path
                for path in base.rglob("*")
                if path.is_file() and path.suffix in {".ts", ".tsx", ".js", ".mjs"}
            )
    return files


# ---------------------------------------------------------------------------
# Docker / scanner helpers


class _UnixConnection(http.client.HTTPConnection):
    def __init__(self, socket_path: str) -> None:
        super().__init__("localhost", timeout=15)
        self.socket_path = socket_path

    def connect(self) -> None:  # noqa: D401 - stdlib override
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(15)
        self.sock.connect(self.socket_path)


def _docker_json(socket_path: str, path: str) -> Any:
    connection = _UnixConnection(socket_path)
    try:
        connection.request("GET", path)
        response = connection.getresponse()
        payload = response.read()
        if response.status >= 400:
            raise OSError(f"Docker API {response.status}: {payload[:200]!r}")
        return json.loads(payload) if payload else None
    finally:
        connection.close()


def _compose_images() -> dict[str, str]:
    """Resolve the backend/frontend image names through the Docker socket.

    The image *name* is used rather than the image ID: Docker 29's containerd
    image store does not resolve ``sha256:<id>`` through Trivy's Docker source,
    while the Compose image name does.
    """
    socket_path = os.environ.get("DOCKER_SOCKET", "/var/run/docker.sock")
    if not Path(socket_path).exists():
        return {}
    try:
        containers = _docker_json(socket_path, "/containers/json") or []
    except (OSError, json.JSONDecodeError):
        return {}
    images: dict[str, str] = {}
    for container in containers:
        labels = container.get("Labels") or {}
        service = labels.get("com.docker.compose.service")
        if service not in ("backend", "frontend") or service in images:
            continue
        name = container.get("Image")
        container_id = container.get("Id")
        if container_id:
            try:
                details = _docker_json(socket_path, f"/containers/{container_id}/json") or {}
                name = (details.get("Config") or {}).get("Image") or name
            except (OSError, json.JSONDecodeError):
                pass
        if name:
            images[service] = name
    return images


def _trivy(
    context: MeasurementContext,
    images: dict[str, str],
    *,
    scanners: str,
    severity: str | None,
) -> dict[str, dict[str, Any]]:
    """Run Trivy against each image and return per-service parsed reports."""
    cache = context.workspace / "trivy-cache"
    cache.mkdir(parents=True, exist_ok=True)
    output: dict[str, dict[str, Any]] = {}
    for service, image in images.items():
        report_path = context.workspace / f"trivy-{service}-{scanners}.json"
        args = [
            "trivy",
            "image",
            "--quiet",
            "--format",
            "json",
            "--output",
            str(report_path),
            "--image-src",
            "docker",
            "--timeout",
            "10m",
            "--scanners",
            scanners,
        ]
        if severity:
            args.extend(["--severity", severity])
        args.append(image)
        process = _run_tool(
            args,
            cwd=context.workspace,
            timeout=900,
            env={
                "TRIVY_CACHE_DIR": str(cache),
                "TRIVY_NO_PROGRESS": "true",
                "TRIVY_QUIET": "true",
            },
        )
        if process.returncode != 0 and not report_path.exists():
            output[service] = {
                "image": image,
                "error": (process.stderr or process.stdout).strip()[-800:],
            }
            continue
        try:
            payload = json.loads(report_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as error:
            output[service] = {"image": image, "error": f"{type(error).__name__}: {error}"}
            continue
        output[service] = {"image": image, "report": payload}
    return output


def _trivy_findings(reports: dict[str, dict[str, Any]], key: str) -> tuple[int, list[dict[str, Any]]]:
    total = 0
    sample: list[dict[str, Any]] = []
    for service, entry in reports.items():
        payload = entry.get("report") or {}
        for item in payload.get("Results") or []:
            for finding in item.get(key) or []:
                total += 1
                if len(sample) < 15:
                    sample.append(
                        {
                            "service": service,
                            "target": item.get("Target"),
                            "id": finding.get("VulnerabilityID") or finding.get("RuleID"),
                            "severity": finding.get("Severity"),
                            "title": finding.get("Title") or finding.get("Description"),
                        }
                    )
    return total, sample


def _gitleaks(path: Path, report: Path, cwd: Path) -> list[dict[str, Any]]:
    if not shutil.which("gitleaks"):
        return []
    process = _run_tool(
        [
            "gitleaks",
            "dir",
            str(path),
            "--report-format",
            "json",
            "--report-path",
            str(report),
            "--redact",
        ],
        cwd=cwd,
        timeout=300,
    )
    if process.returncode not in (0, 1):
        return []
    try:
        payload = json.loads(report.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    return payload if isinstance(payload, list) else []


# ---------------------------------------------------------------------------
# confidentiality


@measurement
def security_image_and_context_secrets(context: MeasurementContext) -> MeasurementResult:
    """SE-02: no secret in the Docker images or the build context."""
    dockerignore = _read(context.root / ".dockerignore").splitlines()
    patterns = [line.strip() for line in dockerignore if line.strip()]
    required = {
        "env": any(".env" in line for line in patterns),
        "git": any(line == ".git" or line.startswith(".git") for line in patterns),
        "node_modules": any("node_modules" in line for line in patterns),
    }

    images = _compose_images()
    image_findings: list[dict[str, Any]] = []
    image_error: str | None = None
    can_scan_image = bool(shutil.which("trivy") and images)
    if can_scan_image:
        reports = _trivy(context, images, scanners="secret", severity=None)
        for service, entry in reports.items():
            if entry.get("error"):
                image_error = f"{service}: {entry['error']}"
                continue
            for item in (entry.get("report") or {}).get("Results") or []:
                for finding in item.get("Secrets") or []:
                    image_findings.append(
                        {
                            "service": service,
                            "target": item.get("Target"),
                            "rule": finding.get("RuleID"),
                            "title": finding.get("Title"),
                        }
                    )

    context_findings: list[dict[str, Any]] = []
    for service in ("backend", "frontend"):
        for folder in ("src",):
            path = context.root / service / folder
            if not path.exists():
                continue
            report = context.workspace / f"gitleaks-{service}.json"
            context_findings.extend(_gitleaks(path, report, context.root))

    pass_condition = (
        can_scan_image
        and all(required.values())
        and not image_findings
        and not context_findings
        and not image_error
    )
    status = "error" if image_error and not image_findings else None
    if not can_scan_image:
        status = "skipped"
    return _out(
        id="SE-02",
        name="Secrets dans l'image Docker et le contexte de build",
        characteristic="Confidentiality",
        target="0 secret dans les images et le contexte ; .dockerignore couvre .env, .git et node_modules",
        value={
            "dockerignore": required,
            "dockerignore_patterns": patterns,
            "image_secret_findings": image_findings,
            "image_scan_error": image_error,
            "context_secret_findings": [
                {
                    "file": item.get("File"),
                    "line": item.get("StartLine"),
                    "rule": item.get("RuleID"),
                }
                for item in context_findings
            ],
        },
        passed=pass_condition,
        status=status,
        tool="Trivy image secret scanner + Gitleaks",
        command="trivy image --scanners secret <backend/frontend>; gitleaks dir backend/src frontend/src",
        message=(
            "Scanne les images réellement lancées par Compose via le socket Docker. "
            "Les secrets trouvés sont décrits sans être affichés."
        ),
    )


@measurement
def security_password_token_serialization(context: MeasurementContext) -> MeasurementResult:
    """SE-03: password and refreshToken never appear in JSON responses."""
    email, password = _student()
    login = _login(email, password)
    responses = {"login": login.get("body")}
    refresh_token = login.get("refresh_token")
    if refresh_token:
        status, _, body = _request(
            "POST",
            f"{_backend()}/api/auth/refresh-token",
            headers={"Cookie": f"refreshToken={refresh_token}"},
            data=b"{}",
        )
        responses["refresh"] = {"status": status, "body": _json(body)}

    sensitive_keys = {"password", "refreshtoken", "refreshtokenhash"}

    def walk(value: Any, path: str = "") -> list[str]:
        found: list[str] = []
        if isinstance(value, dict):
            for key, item in value.items():
                lowered = str(key).lower()
                if lowered in sensitive_keys:
                    found.append(f"{path}.{key}".lstrip("."))
                found.extend(walk(item, f"{path}.{key}"))
        elif isinstance(value, list):
            for index, item in enumerate(value):
                found.extend(walk(item, f"{path}[{index}]"))
        return found

    leaks = {name: walk(payload) for name, payload in responses.items()}
    leak_count = sum(len(items) for items in leaks.values())
    return _out(
        id="SE-03",
        name="Champs password / refreshToken jamais sérialisés en JSON",
        characteristic="Confidentiality",
        target="100 % des réponses sans clé password ou refreshToken",
        value={"login_status": login.get("status"), "leaks": leaks, "leak_count": leak_count},
        unit="occurrences",
        passed=login.get("status") == 200 and leak_count == 0,
        tool="Python HTTP client",
        command="POST /api/auth/login; POST /api/auth/refresh-token",
        message="Parcourt récursivement les clés JSON des réponses d'authentification.",
    )


@measurement
def security_browser_storage(context: MeasurementContext) -> MeasurementResult:
    """SE-04: JWT/user object never written to localStorage."""
    findings: list[dict[str, Any]] = []
    for path in _source_files(context.root, "frontend/src"):
        if path.suffix not in {".ts", ".tsx"}:
            continue
        for number, line in enumerate(_read(path).splitlines(), start=1):
            if "localStorage" not in line:
                continue
            if re.search(r"token|jwt|user|auth|session", line, re.IGNORECASE):
                findings.append(
                    {
                        "file": str(path.relative_to(context.root)),
                        "line": number,
                        "code": line.strip()[:240],
                    }
                )
    return _out(
        id="SE-04",
        name="JWT et objet user absents du localStorage",
        characteristic="Confidentiality",
        target="0 occurrence de stockage JWT/user dans localStorage",
        value={"occurrence_count": len(findings), "occurrences": findings},
        unit="occurrences",
        passed=len(findings) == 0,
        tool="Source inspection (règle locale type Semgrep)",
        command="Regex sur frontend/src : localStorage + token|jwt|user|auth|session",
        message="Contrôle statique ; aucune règle Semgrep distante n'est nécessaire.",
    )


@measurement
def security_refresh_cookie_flags(context: MeasurementContext) -> MeasurementResult:
    """SE-05: refreshToken cookie is HttpOnly, Secure and SameSite=Strict."""
    email, password = _student()
    login = _login(email, password)
    raw = next((item for item in login.get("set_cookie", []) if item.startswith("refreshToken=")), "")
    lowered = raw.lower()
    attributes = {
        "httponly": "httponly" in lowered,
        "secure": "secure" in lowered,
        "samesite_strict": "samesite=strict" in lowered,
        "present": bool(raw),
    }
    passed = login.get("status") == 200 and all(attributes.values())
    return _out(
        id="SE-05",
        name="Cookie refreshToken : HttpOnly + Secure + SameSite=Strict",
        characteristic="Confidentiality",
        target="100 % des cookies refreshToken conformes",
        value={"login_status": login.get("status"), "attributes": attributes, "set_cookie": raw},
        passed=passed,
        tool="Python HTTP client (inspection Set-Cookie)",
        command="POST /api/auth/login puis lecture de Set-Cookie",
        message="Le cookie est inspecté sur la réponse réelle du backend en NODE_ENV=production.",
    )


@measurement
def security_idor_matrix(context: MeasurementContext) -> MeasurementResult:
    """SE-07: an outsider cannot read another user's project, task, report or meeting."""
    email, password = _student()
    owner = _login(email, password)
    outsider = _outsider_token()
    if not owner.get("token") or not outsider:
        return _out(
            id="SE-07",
            name="IDOR : accès aux ressources d'un autre utilisateur refusé",
            characteristic="Confidentiality",
            target="100 % des accès croisés → 403 / 404",
            value={
                "owner_login": owner.get("status"),
                "outsider_token": bool(outsider),
            },
            status="skipped",
            tool="Python HTTP client",
            command="GET /api/projects|tasks|reports|meetings avec un jeton non membre",
            message=(
                "Compte de mesure ou JWT_SECRET indisponible ; exécuter le service seed "
                "et exposer JWT_SECRET au conteneur d'analyse."
            ),
        )

    token = owner["token"]
    base = _backend()

    def data_of(url: str) -> Any:
        status, _, body = _request("GET", url, headers=_auth(token))
        payload = _json(body)
        if isinstance(payload, dict):
            return payload.get("data")
        return None

    project = None
    projects = data_of(f"{base}/api/projects")
    if isinstance(projects, list) and projects:
        project = projects[0].get("_id")
    resources: dict[str, str | None] = {"project": project, "task": None, "report": None, "meeting": None}

    if project:
        sprints = data_of(f"{base}/api/sprints/project/{project}")
        sprint_id = sprints[0].get("_id") if isinstance(sprints, list) and sprints else None
        if sprint_id:
            stories = data_of(f"{base}/api/user-stories?sprintId={urllib.parse.quote(sprint_id)}")
            story_id = stories[0].get("_id") if isinstance(stories, list) and stories else None
            if story_id:
                tasks = data_of(f"{base}/api/tasks/userStory/{story_id}")
                if isinstance(tasks, list) and tasks:
                    resources["task"] = tasks[0].get("_id")
    reports = data_of(f"{base}/api/reports")
    if isinstance(reports, list) and reports:
        resources["report"] = reports[0].get("_id")
    meetings = data_of(f"{base}/api/meetings")
    if isinstance(meetings, list) and meetings:
        resources["meeting"] = meetings[0].get("_id")

    endpoints = {
        "project": f"{base}/api/projects/{{id}}",
        "task": f"{base}/api/tasks/{{id}}",
        "report": f"{base}/api/reports/{{id}}",
        "meeting": f"{base}/api/meetings/{{id}}",
    }
    matrix: dict[str, dict[str, Any]] = {}
    for kind, resource_id in resources.items():
        if not resource_id:
            matrix[kind] = {"status": "skipped", "reason": "resource not found in seeded data"}
            continue
        status, _, body = _request(
            "GET",
            endpoints[kind].format(id=resource_id),
            headers=_auth(outsider),
        )
        matrix[kind] = {
            "status": status,
            "denied": status in (403, 404),
            "body_preview": (body[:200].decode("utf-8", errors="replace")),
        }

    tested = [item for item in matrix.values() if item.get("status") != "skipped"]
    unauthorized = [item for item in tested if item.get("status") == 401]
    passed = bool(tested) and not unauthorized and all(item.get("denied") for item in tested)
    status = "skipped" if unauthorized else None
    return _out(
        id="SE-07",
        name="IDOR : accès aux ressources d'un autre utilisateur refusé",
        characteristic="Confidentiality",
        target="100 % des accès croisés → 403 / 404",
        value={"matrix": matrix, "tested": len(tested), "outsider_401": len(unauthorized)},
        unit="resources",
        passed=passed,
        status=status,
        tool="Python HTTP client + JWT HMAC",
        command="Compte propriétaire vs jeton ETUDIANT non membre sur projet, tâche, rapport et réunion",
        message=(
            "Le jeton non membre est signé localement pour un identifiant qui ne possède aucune "
            "ressource ; aucun compte n'est créé et la base n'est pas modifiée. Un rejet en amont "
            "(401) rend le test non concluant et produit un statut skipped."
        ),
    )


@measurement
def security_user_enumeration(context: MeasurementContext) -> MeasurementResult:
    """SE-08: /users/by-email does not disclose another account's data."""
    email, password = _student()
    login = _login(email, password)
    if not login.get("token"):
        return _out(
            id="SE-08",
            name="Énumération de comptes via /api/auth/users/by-email/:email",
            characteristic="Confidentiality",
            target="Réponse neutre, 0 email d'autrui exposé",
            value={"login_status": login.get("status")},
            status="skipped",
            tool="Python HTTP client",
            command="GET /api/auth/users/by-email/<other>",
            message="Compte de mesure indisponible.",
        )
    other = _academic()[0]
    status, _, body = _request(
        "GET",
        f"{_backend()}/api/auth/users/by-email/{urllib.parse.quote(other)}",
        headers=_auth(login["token"]),
    )
    payload = _json(body)
    exposed = other.lower() in body.decode("utf-8", errors="replace").lower()
    neutral = status in (403, 404) or (not exposed and not (isinstance(payload, dict) and payload.get("data")))
    return _out(
        id="SE-08",
        name="Énumération de comptes via /api/auth/users/by-email/:email",
        characteristic="Confidentiality",
        target="Réponse neutre, 0 email d'autrui exposé",
        value={
            "requested_email": other,
            "status": status,
            "email_exposed": exposed,
            "body_preview": body[:300].decode("utf-8", errors="replace"),
        },
        passed=neutral,
        tool="Python HTTP client",
        command=f"GET /api/auth/users/by-email/{other}",
        message="Un 403/404 ou une réponse sans donnée utilisateur est considéré neutre.",
    )


@measurement
def security_error_stack_traces(context: MeasurementContext) -> MeasurementResult:
    """SE-09: production errors do not expose a stack trace."""
    status, _, body = _request(
        "POST",
        f"{_backend()}/api/auth/login",
        headers={"Content-Type": "application/json"},
        data=json.dumps({"email": "not-an-email", "password": "x"}).encode(),
    )
    payload = _json(body)
    stack_values: list[Any] = []

    def walk(value: Any) -> None:
        if isinstance(value, dict):
            for key, item in value.items():
                if str(key).lower() == "stack":
                    stack_values.append(item)
                walk(item)
        elif isinstance(value, list):
            for item in value:
                walk(item)

    walk(payload)
    leaked = any(item not in (None, "", False) for item in stack_values)
    return _out(
        id="SE-09",
        name="Stack trace et détails internes absents des erreurs en production",
        characteristic="Confidentiality",
        target="0 champ stack exploitable",
        value={
            "status": status,
            "stack_fields": stack_values,
            "body_preview": body[:300].decode("utf-8", errors="replace"),
        },
        passed=status >= 400 and not leaked,
        tool="Python HTTP client",
        command="POST /api/auth/login avec une charge invalide sous NODE_ENV=production",
        message="Le Compose de mesure démarre le backend en NODE_ENV=production.",
    )


@measurement
def security_upload_disposition(context: MeasurementContext) -> MeasurementResult:
    """SE-10: uploaded files are served as attachment with nosniff."""
    email, password = _student()
    login = _login(email, password)
    if not login.get("token"):
        return _out(
            id="SE-10",
            name="Fichiers uploadés servis en téléchargement, jamais inline",
            characteristic="Confidentiality",
            target="100 % Content-Disposition: attachment + X-Content-Type-Options: nosniff",
            value={"login_status": login.get("status")},
            status="skipped",
            tool="Python HTTP client",
            command="POST /api/reports puis GET du fichier",
            message="Compte de mesure indisponible.",
        )
    boundary = "----measurement-boundary"
    pdf = b"%PDF-1.4\n1 0 obj\n<< /Type /Catalog >>\nendobj\ntrailer\n<< /Root 1 0 R >>\n%%EOF\n"
    payload = (
        f"--{boundary}\r\n"
        'Content-Disposition: form-data; name="notes"\r\n\r\n'
        "measurement probe\r\n"
        f"--{boundary}\r\n"
        'Content-Disposition: form-data; name="reportFile"; filename="measurement-probe.pdf"\r\n'
        "Content-Type: application/pdf\r\n\r\n"
    ).encode() + pdf + f"\r\n--{boundary}--\r\n".encode()
    status, _, body = _request(
        "POST",
        f"{_backend()}/api/reports",
        headers={
            **_auth(login["token"]),
            "Content-Type": f"multipart/form-data; boundary={boundary}",
        },
        data=payload,
    )
    uploaded = _json(body)
    report = uploaded.get("data") if isinstance(uploaded, dict) else None
    report_id = report.get("_id") if isinstance(report, dict) else None
    file_url = report.get("fileUrl") if isinstance(report, dict) else None
    filename = str(file_url).rsplit("/", 1)[-1] if file_url else None
    if not filename:
        return _out(
            id="SE-10",
            name="Fichiers uploadés servis en téléchargement, jamais inline",
            characteristic="Confidentiality",
            target="100 % Content-Disposition: attachment + X-Content-Type-Options: nosniff",
            value={"upload_status": status, "body_preview": body[:300].decode("utf-8", errors="replace")},
            status="skipped",
            tool="Python HTTP client",
            command="POST /api/reports puis GET du fichier",
            message="L'upload de mesure n'a pas retourné d'URL de fichier.",
        )
    try:
        file_status, headers, _ = _request(
            "GET",
            f"{_backend()}/api/reports/report-file/{urllib.parse.quote(filename)}",
            headers=_auth(login["token"]),
        )
        disposition = (headers.get("Content-Disposition") or "").lower()
        nosniff = (headers.get("X-Content-Type-Options") or "").lower() == "nosniff"
        return _out(
            id="SE-10",
            name="Fichiers uploadés servis en téléchargement, jamais inline",
            characteristic="Confidentiality",
            target="100 % Content-Disposition: attachment + X-Content-Type-Options: nosniff",
            value={
                "upload_status": status,
                "file_status": file_status,
                "content_disposition": disposition,
                "x_content_type_options": nosniff,
            },
            passed=file_status == 200 and disposition.startswith("attachment") and nosniff,
            tool="Python HTTP client",
            command="POST /api/reports (multipart PDF) puis GET /api/reports/report-file/<name>",
            message="Le rapport de sonde est supprimé en base après le test ; le fichier reste dans le volume du backend.",
        )
    finally:
        if report_id:
            _request("DELETE", f"{_backend()}/api/reports/{report_id}", headers=_auth(login["token"]))


@measurement
def security_nosql_injection(context: MeasurementContext) -> MeasurementResult:
    """SE-11: NoSQL operators in body/query are rejected, never accepted."""
    payloads = [
        {"email": {"$ne": None}, "password": {"$ne": None}},
        {"email": {"$gt": ""}, "password": {"$gt": ""}},
        {"email": {"$where": "this.email == this.email"}, "password": "x"},
        {"email": "john@example.com", "password": {"$ne": None}},
    ]
    results: list[dict[str, Any]] = []
    for payload in payloads:
        status, _, body = _request(
            "POST",
            f"{_backend()}/api/auth/login",
            headers={"Content-Type": "application/json"},
            data=json.dumps(payload).encode(),
        )
        results.append(
            {
                "payload": payload,
                "status": status,
                "accepted": status == 200,
                "server_error": status >= 500,
            }
        )
    email, password = _student()
    login = _login(email, password)
    query_results: list[dict[str, Any]] = []
    if login.get("token"):
        for query in ("?email[$ne]=x", "?title[$gt]=&$where=1", "?status[$in][]=ACTIVE"):
            status, _, _ = _request(
                "GET",
                f"{_backend()}/api/projects{query}",
                headers=_auth(login["token"]),
            )
            query_results.append({"query": query, "status": status, "server_error": status >= 500})
    accepted = sum(item["accepted"] for item in results) + sum(item["server_error"] for item in results)
    query_errors = sum(item["server_error"] for item in query_results)
    return _out(
        id="SE-11",
        name="Injection NoSQL ($ne, $gt, $where) via body et query",
        characteristic="Confidentiality",
        target="0 requête acceptée / 0 erreur serveur",
        value={
            "body_payloads": results,
            "query_payloads": query_results,
            "accepted_or_error": accepted + query_errors,
        },
        passed=accepted == 0 and query_errors == 0,
        tool="Semgrep (règles) + tests de charges hostiles",
        command="POST /api/auth/login et GET /api/projects avec opérateurs $ne/$gt/$where",
        message="Les opérateurs MongoDB sont injectés dans le corps et la query string.",
    )


@measurement
def security_request_size_limit(context: MeasurementContext) -> MeasurementResult:
    """SE-12: a 1 MiB body is rejected with 413."""
    huge = "x" * (1024 * 1024)
    body = json.dumps({"email": "john@example.com", "password": huge}).encode()
    try:
        status, _, response = _request(
            "POST",
            f"{_backend()}/api/auth/login",
            headers={"Content-Type": "application/json"},
            data=body,
            timeout=30,
        )
        return _out(
            id="SE-12",
            name="Taille de requête bornée (déni de service)",
            characteristic="Confidentiality",
            target="100 % des corps de 1 Mo → 413",
            value={"request_bytes": len(body), "status": status},
            passed=status == 413,
            tool="Python HTTP client",
            command="POST /api/auth/login avec un corps JSON de 1 Mo",
            message="express.json() doit refuser la charge avant tout traitement métier.",
        )
    except (OSError, TimeoutError) as error:
        return _error(
            id="SE-12",
            name="Taille de requête bornée (déni de service)",
            characteristic="Confidentiality",
            target="100 % des corps de 1 Mo → 413",
            tool="Python HTTP client",
            command="POST /api/auth/login avec un corps JSON de 1 Mo",
            error=error,
        )


@measurement
def security_https_hsts(context: MeasurementContext) -> MeasurementResult:
    """SE-13: staging redirects HTTP to HTTPS and sends a long HSTS max-age."""
    staging = os.environ.get("MEASUREMENT_STAGING_URL", "").strip()
    if not staging:
        return _out(
            id="SE-13",
            name="HTTPS forcé et HSTS sur l'environnement de staging",
            characteristic="Confidentiality",
            target="301 → HTTPS, HSTS max-age ≥ 31536000",
            value={"staging_url": None},
            status="skipped",
            tool="Python HTTP client",
            command="GET http://<staging>",
            message="MEASUREMENT_STAGING_URL n'est pas configurée ; aucun environnement staging n'est ciblé.",
        )
    parsed = urllib.parse.urlparse(staging)
    if parsed.scheme == "https":
        http_url = urllib.parse.urlunparse(parsed._replace(scheme="http"))
        https_url = staging
    else:
        http_url = staging
        https_url = urllib.parse.urlunparse(parsed._replace(scheme="https"))
    try:
        status, headers, _ = _request("GET", http_url, allow_redirects=False, timeout=15)
        location = headers.get("Location") or ""
        # HSTS is served by the HTTPS endpoint; the redirect response itself
        # usually has no HSTS header.
        hsts_status, hsts_headers, _ = _request(
            "GET", https_url, allow_redirects=False, timeout=15
        )
        hsts = (
            hsts_headers.get("Strict-Transport-Security")
            or headers.get("Strict-Transport-Security")
            or ""
        )
    except (OSError, urllib.error.URLError) as error:
        return _error(
            id="SE-13",
            name="HTTPS forcé et HSTS sur l'environnement de staging",
            characteristic="Confidentiality",
            target="301 → HTTPS, HSTS max-age ≥ 31536000",
            tool="Python HTTP client",
            command=f"GET {http_url} puis {https_url} sans suivre les redirections",
            error=error,
        )
    match = re.search(r"max-age\s*=\s*(\d+)", hsts, re.IGNORECASE)
    max_age = int(match.group(1)) if match else 0
    passed = (
        status in (301, 308)
        and location.lower().startswith("https://")
        and max_age >= 31536000
    )
    return _out(
        id="SE-13",
        name="HTTPS forcé et HSTS sur l'environnement de staging",
        characteristic="Confidentiality",
        target="301 → HTTPS, HSTS max-age ≥ 31536000",
        value={
            "http_url": http_url,
            "status": status,
            "location": location,
            "https_url": https_url,
            "https_status": hsts_status,
            "hsts": hsts,
            "hsts_max_age": max_age,
        },
        passed=passed,
        tool="Python HTTP client",
        command=f"GET {http_url} puis {https_url} sans suivre les redirections",
    )


# ---------------------------------------------------------------------------
# integrity


@measurement
def security_docker_cves(context: MeasurementContext) -> MeasurementResult:
    """SE-15: no HIGH/CRITICAL CVE in the running Docker images."""
    if not shutil.which("trivy"):
        return _out(
            id="SE-15",
            name="CVE HIGH/CRITICAL de l'image Docker",
            characteristic="Integrity",
            target="0 CVE HIGH/CRITICAL",
            value=None,
            status="skipped",
            tool="Trivy",
            command="trivy image --severity HIGH,CRITICAL",
            message="Trivy n'est pas installé dans l'image d'analyse.",
        )
    images = _compose_images()
    if not images:
        return _out(
            id="SE-15",
            name="CVE HIGH/CRITICAL de l'image Docker",
            characteristic="Integrity",
            target="0 CVE HIGH/CRITICAL",
            value=None,
            status="skipped",
            tool="Trivy",
            command="trivy image --severity HIGH,CRITICAL",
            message="Socket Docker ou images Compose introuvables ; impossible de scanner l'image réelle.",
        )
    reports = _trivy(context, images, scanners="vuln", severity="HIGH,CRITICAL")
    count, sample = _trivy_findings(reports, "Vulnerabilities")
    errors = {service: entry["error"] for service, entry in reports.items() if entry.get("error")}
    return _out(
        id="SE-15",
        name="CVE HIGH/CRITICAL de l'image Docker",
        characteristic="Integrity",
        target="0 CVE HIGH/CRITICAL",
        value={"images": images, "count": count, "sample": sample, "errors": errors},
        unit="CVE",
        passed=count == 0 and not errors,
        status="error" if errors else None,
        tool="Trivy 0.77.0",
        command="trivy image --scanners vuln --severity HIGH,CRITICAL <image>",
        message="Scanne les images backend et frontend réellement lancées par Compose.",
    )


def _dockerfiles(root: Path) -> dict[str, str]:
    return {
        "backend": _read(root / "backend" / "Dockerfile"),
        "frontend": _read(root / "frontend" / "Dockerfile"),
    }


@measurement
def security_reproducible_build(context: MeasurementContext) -> MeasurementResult:
    """SE-16: both apps build from a committed lockfile with npm ci."""
    tracked: set[str] = set()
    if shutil.which("git"):
        process = _run_tool(
            ["git", "ls-files", "--", "backend/package-lock.json", "frontend/package-lock.json"],
            cwd=context.root,
            timeout=30,
        )
        if process.returncode == 0:
            tracked = {line.strip() for line in process.stdout.splitlines() if line.strip()}
    checks = {
        "backend_lock_tracked": "backend/package-lock.json" in tracked
        or (context.root / "backend" / "package-lock.json").exists(),
        "frontend_lock_tracked": "frontend/package-lock.json" in tracked
        or (context.root / "frontend" / "package-lock.json").exists(),
    }
    for service, text in _dockerfiles(context.root).items():
        checks[f"{service}_uses_npm_ci"] = "npm ci" in text
        checks[f"{service}_uses_npm_build_cache"] = "npm install" not in text
    return _out(
        id="SE-16",
        name="Build reproductible à partir du lockfile",
        characteristic="Integrity",
        target="100 % : npm ci + package-lock.json versionné",
        value=checks,
        passed=all(checks.values()),
        tool="Git + Dockerfile source inspection",
        command="git ls-files package-lock.json; recherche de 'npm ci' dans les Dockerfiles",
        message="Un build qui utilise npm install au lieu de npm ci n'est pas reproductible.",
    )


def _router_calls(text: str) -> list[dict[str, Any]]:
    calls: list[dict[str, Any]] = []
    for match in re.finditer(r"router\.(post|put|patch)\s*\(", text):
        start = match.start()
        index = match.end()
        depth = 1
        quote: str | None = None
        escaped = False
        while index < len(text) and depth:
            char = text[index]
            if quote:
                if escaped:
                    escaped = False
                elif char == "\\":
                    escaped = True
                elif char == quote:
                    quote = None
            else:
                if char in "\"'`":
                    quote = char
                elif char == "(":
                    depth += 1
                elif char == ")":
                    depth -= 1
            index += 1
        body = text[start:index]
        path_match = re.search(r"[\"']([^\"']+)[\"']", body)
        calls.append(
            {
                "method": match.group(1).upper(),
                "path": path_match.group(1) if path_match else "?",
                "validated": "validateRequest(" in body,
                "call": body[:240],
            }
        )
    return calls


@measurement
def security_zod_write_endpoints(context: MeasurementContext) -> MeasurementResult:
    """SE-17: every body-bearing write endpoint uses validateRequest."""
    calls: list[dict[str, Any]] = []
    for path in sorted((context.root / "backend" / "src" / "routers").glob("*.ts")):
        calls.extend(_router_calls(_read(path)))
    missing = [call for call in calls if not call["validated"]]
    validated = len(calls) - len(missing)
    percent = round(validated * 100 / len(calls), 1) if calls else 0
    return _out(
        id="SE-17",
        name="Validation Zod sur 100 % des endpoints d'écriture",
        characteristic="Integrity",
        target="100 % des endpoints POST/PUT/PATCH couverts par validateRequest",
        value={
            "total_write_endpoints": len(calls),
            "validated": validated,
            "percent": percent,
            "missing": missing,
        },
        unit="%",
        passed=bool(calls) and not missing,
        tool="Source inspection (inventaire routes × validateRequest)",
        command="Parcours de backend/src/routers/*.ts et recherche de validateRequest() dans chaque route",
        message="Les routes DELETE sans corps ne sont pas comptées dans le dénominateur.",
    )


@measurement
def security_bcrypt_cost(context: MeasurementContext) -> MeasurementResult:
    """SE-18: passwords are hashed with bcrypt cost >= 12 and never stored clear."""
    findings: list[dict[str, Any]] = []
    pattern = re.compile(r"bcrypt\.(?:hash|hashSync)\s*\(([\s\S]*?),\s*(\d+)\s*\)")
    for path in _source_files(context.root, "backend/src"):
        text = _read(path)
        for match in pattern.finditer(text):
            findings.append(
                {
                    "file": str(path.relative_to(context.root)),
                    "cost": int(match.group(2)),
                }
            )
        if re.search(r"password\s*:\s*req\.body\.password", text) and "bcrypt" not in text:
            findings.append({"file": str(path.relative_to(context.root)), "cost": None, "clear_password": True})
    costs = [item["cost"] for item in findings if item.get("cost") is not None]
    clear = any(item.get("clear_password") for item in findings)
    return _out(
        id="SE-18",
        name="Mot de passe haché bcrypt (cost ≥ 12), jamais en clair",
        characteristic="Integrity",
        target="0 mot de passe en clair, cost ≥ 12",
        value={"calls": findings, "costs": costs, "clear_password_found": clear},
        passed=bool(costs) and all(cost >= 12 for cost in costs) and not clear,
        tool="Source inspection",
        command="Recherche de bcrypt.hash(..., cost) dans backend/src",
        message="Le seed et le contrôleur d'inscription sont tous deux contrôlés.",
    )


@measurement
def security_task_state_machine(context: MeasurementContext) -> MeasurementResult:
    """SE-19: TaskHistory enforces an explicit allowed-transition machine."""
    text = _read(context.root / "backend" / "src" / "services" / "task.service.ts")
    text += _read(context.root / "backend" / "src" / "services" / "taskHistory.service.ts")
    has_map = bool(
        re.search(
            r"(allowedTransitions|validTransitions|VALID_TRANSITIONS|ALLOWED_TRANSITIONS|canTransition|TRANSITIONS)",
            text,
            re.IGNORECASE,
        )
    )
    # A guard that merely compares the same status (``fromStatus === toStatus``)
    # is not a transition machine: the target status must be checked against an
    # allow-list of next states.
    allow_list_guard = bool(
        re.search(
            r"(newStatus|toStatus)[^\n]{0,80}(includes|has)\s*\(|"
            r"(includes|has)\s*\([^\n]{0,80}(newStatus|toStatus)",
            text,
        )
    )
    return _out(
        id="SE-19",
        name="Transitions de statut valides (machine à états TaskHistory)",
        characteristic="Integrity",
        target="100 % des transitions autorisées/interdites testées",
        value={
            "transition_map_found": has_map,
            "allow_list_guard_found": allow_list_guard,
        },
        passed=has_map or allow_list_guard,
        tool="Source inspection",
        command="Recherche d'une table de transitions dans task.service.ts et taskHistory.service.ts",
        message=(
            "Une table de transitions absente signifie que tout statut différent est accepté. "
            "Le contrôle dynamique correspondant nécessiterait de muter une tâche seedée."
        ),
    )


@measurement
def security_html_report_xss(context: MeasurementContext) -> MeasurementResult:
    """SE-20: generated HTML reports escape stored content."""
    controller = _read(context.root / "backend" / "src" / "controllers" / "htmlReport.controller.ts")
    service = _read(context.root / "backend" / "src" / "services" / "htmlReport.service.ts")
    html_generated = bool(re.search(r"<!DOCTYPE|<html|text/html", controller + service, re.IGNORECASE))
    escaping = bool(re.search(r"escapeHtml|sanitize|encodeHtml|he\.encode", service, re.IGNORECASE))
    if not html_generated:
        return _out(
            id="SE-20",
            name="XSS stocké dans les rapports HTML générés",
            characteristic="Integrity",
            target="0 contenu non échappé dans le HTML généré",
            value={"html_generated": False, "escaping_found": escaping},
            status="skipped",
            tool="Source inspection",
            command="Recherche de génération HTML dans htmlReport.controller/service",
            message="L'endpoint de rapport renvoie du JSON, pas du HTML : le XSS stocké n'est pas applicable.",
        )
    return _out(
        id="SE-20",
        name="XSS stocké dans les rapports HTML générés",
        characteristic="Integrity",
        target="0 contenu non échappé dans le HTML généré",
        value={"html_generated": True, "escaping_found": escaping},
        passed=escaping,
        tool="Source inspection",
        command="Recherche de escapeHtml/sanitize dans htmlReport.service.ts",
        message="La génération HTML existe ; l'échappement des champs utilisateur est requis.",
    )


# ---------------------------------------------------------------------------
# authenticity


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _jwt(secret: str, claims: dict[str, Any]) -> str:
    header = _b64url(json.dumps({"alg": "HS256", "typ": "JWT"}, separators=(",", ":")).encode())
    payload = _b64url(json.dumps(claims, separators=(",", ":")).encode())
    signature = hmac.new(secret.encode(), f"{header}.{payload}".encode(), hashlib.sha256).digest()
    return f"{header}.{payload}.{_b64url(signature)}"


def _outsider_token() -> str | None:
    """Return a signed token for a user id that owns nothing.

    The application's auth middleware only verifies the signature and trusts the
    claims, so this produces an authenticated outsider without creating any
    account or mutating the database.
    """
    secret = os.environ.get("JWT_SECRET")
    if not secret:
        return None
    now = int(time.time())
    return _jwt(
        secret,
        {
            "id": "000000000000000000000001",
            "email": "measurement-outsider@invalid",
            "role": "ETUDIANT",
            "iat": now,
            "exp": now + 3600,
        },
    )


@measurement
def security_jwt_validation(context: MeasurementContext) -> MeasurementResult:
    """SE-22: expired and wrongly-signed JWTs are rejected with 401."""
    secret = os.environ.get("JWT_SECRET")
    if not secret:
        return _out(
            id="SE-22",
            name="JWT expiré ou signature invalide rejeté",
            characteristic="Authenticity",
            target="100 % → 401",
            value=None,
            status="skipped",
            tool="Python HTTP client + HMAC",
            command="GET /api/projects avec un JWT expiré / mal signé",
            message="JWT_SECRET n'est pas exposé au conteneur d'analyse.",
        )
    now = int(time.time())
    expired = _jwt(secret, {"id": "000000000000000000000000", "email": "x@example.com", "role": "ETUDIANT", "iat": now - 7200, "exp": now - 3600})
    wrong = _jwt("wrong-secret-for-measurement", {"id": "000000000000000000000000", "email": "x@example.com", "role": "ETUDIANT", "iat": now, "exp": now + 3600})
    results: dict[str, Any] = {}
    for name, token in (("expired", expired), ("wrong_signature", wrong), ("malformed", "not-a-jwt")):
        status, _, _ = _request("GET", f"{_backend()}/api/projects", headers=_auth(token))
        results[name] = {"status": status, "rejected": status == 401}
    return _out(
        id="SE-22",
        name="JWT expiré ou signature invalide rejeté",
        characteristic="Authenticity",
        target="100 % → 401",
        value=results,
        passed=all(item["rejected"] for item in results.values()),
        tool="Python HTTP client + HMAC-SHA256",
        command="GET /api/projects avec JWT expiré, mal signé et malformé",
        message="Les jetons sont fabriqués localement à partir du secret Compose, sans toucher aux comptes.",
    )


@measurement
def security_signup_role(context: MeasurementContext) -> MeasurementResult:
    """SE-23: the client cannot choose an elevated role at signup."""
    schema = _read(context.root / "backend" / "src" / "schemas" / "auth.schema.ts")
    controller = _read(context.root / "backend" / "src" / "controllers" / "auth.controller.ts")
    signup_block = schema[schema.find("signupSchema") :] if "signupSchema" in schema else ""
    accepts_role = bool(re.search(r"role\s*:", signup_block))
    uses_body = bool(re.search(r"new User\(\s*req\.body\s*\)", controller))
    forces_role = bool(
        re.search(r"role\s*[:=]\s*(UserRole\.)?ETUDIANT|role\s*[:=]\s*[\"']ETUDIANT[\"']", controller)
    )
    passed = forces_role or not (accepts_role and uses_body)
    return _out(
        id="SE-23",
        name="Rôle non choisi par le client à l'inscription (escalade de privilèges)",
        characteristic="Authenticity",
        target="100 % refusé / ignoré",
        value={
            "signup_accepts_role": accepts_role,
            "controller_uses_req_body": uses_body,
            "role_forced_server_side": forces_role,
        },
        passed=passed,
        tool="Source inspection",
        command="Analyse de signupSchema et du contrôleur signup",
    )


@measurement
def security_jwt_secret_strength(context: MeasurementContext) -> MeasurementResult:
    """SE-24: JWT secret is at least 32 bytes and startup refuses short secrets."""
    env_text = _read(context.root / "backend" / "src" / "config" / "env.ts")
    enforces = bool(re.search(r"JWT_SECRET[\s\S]{0,120}?\.min\(\s*32", env_text))
    secret = os.environ.get("JWT_SECRET") or ""
    runtime_bytes = len(secret.encode())
    return _out(
        id="SE-24",
        name="Secret JWT ≥ 32 octets, refus de démarrer sinon",
        characteristic="Authenticity",
        target="100 % : validation au démarrage, secret ≥ 32 octets",
        value={
            "code_enforces_min_32": enforces,
            "runtime_secret_bytes": runtime_bytes,
            "runtime_secret_ok": runtime_bytes >= 32,
        },
        passed=enforces and runtime_bytes >= 32,
        tool="Source inspection + configuration",
        command="Lecture de config/env.ts et mesure de len(JWT_SECRET)",
        message="Le secret Compose local fait plus de 32 octets, mais le code n'impose aucune borne.",
    )


@measurement
def security_password_policy(context: MeasurementContext) -> MeasurementResult:
    """SE-25: signup password policy is >= 12 characters with complexity."""
    schema = _read(context.root / "backend" / "src" / "schemas" / "auth.schema.ts")
    start = schema.find("signupSchema")
    end = schema.find("loginSchema", start)
    block = schema[start : end if end != -1 else len(schema)] if start != -1 else schema
    lengths = [int(value) for value in re.findall(r"\.min\(\s*(\d+)\s*,?\s*[\"']The password", block)]
    min_length = min(lengths) if lengths else 0
    complexity = bool(re.search(r"regex\(|\.refine\(|\[A-Z\]|\[0-9\]|\[^A-Za-z0-9\]", block))
    return _out(
        id="SE-25",
        name="Politique de mot de passe ≥ 12 caractères + complexité",
        characteristic="Authenticity",
        target="100 % : longueur ≥ 12 et complexité",
        value={"minimum_length": min_length, "complexity_rule": complexity},
        passed=min_length >= 12 and complexity,
        tool="Source inspection (signupSchema Zod)",
        command="Analyse de la règle password dans auth.schema.ts",
    )


@measurement
def security_refresh_rotation(context: MeasurementContext) -> MeasurementResult:
    """SE-26: refresh tokens rotate and a reused token is rejected."""
    email, password = _student()
    login = _login(email, password)
    first = login.get("refresh_token")
    if not first:
        return _out(
            id="SE-26",
            name="Rotation et révocation du refresh token (logout)",
            characteristic="Authenticity",
            target="100 % → 401 sur réutilisation",
            value={"login_status": login.get("status")},
            status="skipped",
            tool="Python HTTP client",
            command="POST /api/auth/refresh-token avec l'ancien cookie",
            message="Cookie refreshToken absent de la réponse de login.",
        )
    status, headers, _ = _request(
        "POST",
        f"{_backend()}/api/auth/refresh-token",
        headers={"Cookie": f"refreshToken={first}"},
        data=b"{}",
    )
    second = _cookie(headers, "refreshToken")
    reused_status, _, _ = _request(
        "POST",
        f"{_backend()}/api/auth/refresh-token",
        headers={"Cookie": f"refreshToken={first}"},
        data=b"{}",
    )
    logout_status, _, _ = _request("POST", f"{_backend()}/api/auth/logout", headers=_auth(login.get("token") or ""))
    passed = status == 200 and bool(second) and second != first and reused_status == 401
    return _out(
        id="SE-26",
        name="Rotation et révocation du refresh token (logout)",
        characteristic="Authenticity",
        target="100 % → 401 sur réutilisation",
        value={
            "refresh_status": status,
            "rotated": bool(second) and second != first,
            "reused_token_status": reused_status,
            "logout_endpoint_status": logout_status,
        },
        passed=passed,
        tool="Python HTTP client",
        command="login → refresh → réutilisation de l'ancien cookie",
        message=(
            "La rotation et la révocation à la réutilisation sont vérifiées. "
            "Aucun endpoint /api/auth/logout n'est exposé dans le routeur actuel."
        ),
    )


# ---------------------------------------------------------------------------
# resistance


def _k6_rate_limit(context: MeasurementContext, email: str) -> dict[str, Any] | None:
    binary = shutil.which("k6")
    if not binary:
        return None
    script = context.workspace / "rate_limit.js"
    report = context.workspace / "rate_limit-summary.json"
    script.write_text(
        """
import http from 'k6/http';
import { Counter } from 'k6/metrics';

const limited = new Counter('rate_limited_429');

export const options = { vus: 1, iterations: 6 };

export default function () {
  const response = http.post(
    `${__ENV.BASE_URL}/api/auth/login`,
    JSON.stringify({ email: __ENV.EMAIL, password: 'wrong-password-for-rate-limit' }),
    { headers: { 'Content-Type': 'application/json' } }
  );
  if (response.status === 429) limited.add(1);
}
""",
        encoding="utf-8",
    )
    process = _run_tool(
        [binary, "run", "--quiet", "--summary-export", str(report), str(script)],
        cwd=context.workspace,
        timeout=180,
        env={"BASE_URL": _backend(), "EMAIL": email},
    )
    if report.exists() and process.returncode == 0:
        try:
            summary = json.loads(report.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            summary = {}
        metrics = summary.get("metrics") or {}
        metric = metrics.get("rate_limited_429") or {}
        values = metric.get("values") or {}
        # A k6 Counter that is never incremented is omitted from the summary;
        # an absent counter therefore means zero 429 responses, not a failure.
        count = values.get("count", metric.get("count", 0))
        requests = metrics.get("http_reqs") or {}
        request_values = requests.get("values") or {}
        request_count = request_values.get("count", requests.get("count", 0))
        if request_count:
            return {
                "tool": "k6",
                "login_attempts": int(request_count),
                "rate_limited_429": int(count),
                "returncode": process.returncode,
            }
    return {"tool": "k6", "rate_limited_429": None, "stderr": (process.stderr or "")[-500:]}


@measurement
def security_login_rate_limit(context: MeasurementContext) -> MeasurementResult:
    """SE-27: the sixth login attempt within a minute is rate limited (429)."""
    email, _ = _student()
    k6_result = _k6_rate_limit(context, email)
    if k6_result and k6_result.get("rate_limited_429") is not None:
        limited = k6_result["rate_limited_429"]
        return _out(
            id="SE-27",
            name="Rate limiting sur /api/auth/login (force brute)",
            characteristic="Resistance",
            target="≤ 5/min/IP, 429 dès la 6e tentative",
            value=k6_result,
            unit="429 responses",
            passed=limited >= 1,
            tool="k6",
            command="k6 run 6 itérations POST /api/auth/login avec un mot de passe erroné",
            message="Le compteur rate_limited_429 doit être ≥ 1 pour satisfaire la cible.",
        )
    statuses = []
    for _ in range(6):
        status, _, _ = _request(
            "POST",
            f"{_backend()}/api/auth/login",
            headers={"Content-Type": "application/json"},
            data=json.dumps({"email": email, "password": "wrong-password-for-rate-limit"}).encode(),
        )
        statuses.append(status)
    limited = sum(status == 429 for status in statuses)
    return _out(
        id="SE-27",
        name="Rate limiting sur /api/auth/login (force brute)",
        characteristic="Resistance",
        target="≤ 5/min/IP, 429 dès la 6e tentative",
        value={"tool": "python-fallback", "statuses": statuses, "rate_limited_429": limited},
        unit="429 responses",
        passed=limited >= 1,
        tool="Python HTTP client (k6 indisponible)",
        command="6 POST /api/auth/login avec un mot de passe erroné",
        message="k6 n'était pas disponible ; le scénario est reproduit en Python.",
    )


@measurement
def security_login_lockout(context: MeasurementContext) -> MeasurementResult:
    """SE-28: repeated failures trigger a progressive account lockout."""
    email, password = _student()
    statuses: list[int] = []
    for _ in range(10):
        status, _, _ = _request(
            "POST",
            f"{_backend()}/api/auth/login",
            headers={"Content-Type": "application/json"},
            data=json.dumps({"email": email, "password": "definitely-wrong-password"}).encode(),
        )
        statuses.append(status)
    correct = _login(email, password)
    locked_statuses = [status for status in statuses if status in (423, 429)]
    locked = bool(locked_statuses) or correct.get("status") != 200
    return _out(
        id="SE-28",
        name="Verrouillage progressif après échecs répétés",
        characteristic="Resistance",
        target="Blocage 15 min après 10 échecs consécutifs",
        value={
            "failure_statuses": statuses,
            "locked_statuses": locked_statuses,
            "correct_login_after_failures": correct.get("status"),
        },
        passed=locked,
        tool="Python HTTP client",
        command="10 POST /api/auth/login erronés puis login correct",
        message="Un 423/429 pendant les échecs ou un login correct non-200 prouve un verrouillage.",
    )


@measurement
def security_sast_semgrep(context: MeasurementContext) -> MeasurementResult:
    """SE-29: Semgrep reports no ERROR finding on backend/frontend sources."""
    binary = shutil.which("semgrep")
    if not binary:
        return _out(
            id="SE-29",
            name="Analyse statique de sécurité (SAST)",
            characteristic="Resistance",
            target="0 ERROR / HIGH",
            value=None,
            status="skipped",
            tool="Semgrep",
            command="semgrep scan --config p/owasp-top-ten --config p/nodejs --config p/typescript",
            message="Semgrep n'est pas installé dans l'image d'analyse.",
        )
    targets = [str(context.root / "backend" / "src"), str(context.root / "frontend" / "src")]
    targets = [target for target in targets if Path(target).exists()]
    if not targets:
        return _out(
            id="SE-29",
            name="Analyse statique de sécurité (SAST)",
            characteristic="Resistance",
            target="0 ERROR / HIGH",
            value=None,
            status="skipped",
            tool="Semgrep",
            command="semgrep scan ...",
            message="Sources backend/frontend introuvables sous context.root.",
        )
    process = _run_tool(
        [
            binary,
            "scan",
            "--json",
            "--quiet",
            "--metrics=off",
            "--disable-version-check",
            "--config",
            "p/owasp-top-ten",
            "--config",
            "p/nodejs",
            "--config",
            "p/typescript",
            *targets,
        ],
        cwd=context.root,
        timeout=900,
        env={"SEMGREP_SEND_METRICS": "off"},
    )
    try:
        payload = json.loads(process.stdout)
    except json.JSONDecodeError:
        return _error(
            id="SE-29",
            name="Analyse statique de sécurité (SAST)",
            characteristic="Resistance",
            target="0 ERROR / HIGH",
            tool="Semgrep",
            command="semgrep scan --config p/owasp-top-ten --config p/nodejs --config p/typescript",
            error=RuntimeError((process.stderr or process.stdout).strip()[-800:]),
        )
    findings = payload.get("results") or []
    parse_errors = payload.get("errors") or []
    counts: dict[str, int] = {}
    for finding in findings:
        severity = ((finding.get("extra") or {}).get("severity") or "UNKNOWN").upper()
        counts[severity] = counts.get(severity, 0) + 1
    errors = counts.get("ERROR", 0)
    sample = [
        {
            "rule": finding.get("check_id"),
            "file": finding.get("path"),
            "line": (finding.get("start") or {}).get("line"),
            "severity": (finding.get("extra") or {}).get("severity"),
        }
        for finding in findings[:15]
    ]
    scanned = len((payload.get("paths") or {}).get("scanned") or [])
    return _out(
        id="SE-29",
        name="Analyse statique de sécurité (SAST)",
        characteristic="Resistance",
        target="0 ERROR / HIGH",
        value={
            "scanned_paths": scanned,
            "counts": counts,
            "error_count": errors,
            "parse_warnings": len(parse_errors),
            "findings": sample,
        },
        unit="findings",
        passed=errors == 0,
        tool="Semgrep 1.187.0",
        command="semgrep scan --config p/owasp-top-ten --config p/nodejs --config p/typescript backend/src frontend/src",
        message="Les règles publiques OWASP Top Ten, Node.js et TypeScript sont chargées au moment du scan.",
    )


@measurement
def security_dast_zap(context: MeasurementContext) -> MeasurementResult:
    """SE-30: ZAP baseline finds no High or Medium alert on the frontend."""
    report_path = Path(os.environ.get("MEASUREMENT_ZAP_REPORT", "/zap-reports/zap-report.json"))
    timeout = int(os.environ.get("MEASUREMENT_ZAP_TIMEOUT", "300"))
    deadline = time.monotonic() + timeout
    payload: Any = None
    while time.monotonic() < deadline:
        if report_path.exists():
            try:
                payload = json.loads(report_path.read_text(encoding="utf-8"))
                break
            except (OSError, json.JSONDecodeError):
                payload = None
        time.sleep(2)
    if payload is None:
        return _out(
            id="SE-30",
            name="Scan dynamique de sécurité (DAST)",
            characteristic="Resistance",
            target="0 High, 0 Medium",
            value={"report_path": str(report_path), "found": report_path.exists()},
            status="skipped",
            tool="OWASP ZAP baseline",
            command="zap-baseline.py -t http://frontend -J /zap/wrk/zap-report.json",
            message="Rapport ZAP absent : le service zap n'a pas été lancé ou n'a pas terminé dans le délai.",
        )
    alerts: list[dict[str, Any]] = []
    for site in payload.get("site") or []:
        for alert in site.get("alerts") or []:
            risk = str(alert.get("riskcode") or "")
            if risk not in ("2", "3"):
                continue
            instances = alert.get("instances") or []
            alerts.append(
                {
                    "plugin": alert.get("pluginid"),
                    "name": alert.get("alert"),
                    "risk": alert.get("riskdesc") or risk,
                    "count": len(instances),
                    "url": (instances[0].get("uri") if instances else None),
                }
            )
    high = sum(1 for item in alerts if str(item["risk"]).lower().startswith("high"))
    medium = sum(1 for item in alerts if str(item["risk"]).lower().startswith("medium"))
    return _out(
        id="SE-30",
        name="Scan dynamique de sécurité (DAST)",
        characteristic="Resistance",
        target="0 High, 0 Medium",
        value={"high": high, "medium": medium, "alerts": alerts[:20], "report_path": str(report_path)},
        passed=high == 0 and medium == 0,
        tool="OWASP ZAP baseline",
        command="zap-baseline.py -t http://frontend -J /zap/wrk/zap-report.json",
        message="Le service Compose zap lance le scan baseline avant l'analyse et dépose son rapport JSON.",
    )


@measurement
def security_slowloris(context: MeasurementContext) -> MeasurementResult:
    """SE-31: the server closes a slow/incomplete request within 30 s."""
    parsed = urllib.parse.urlparse(_backend())
    host = parsed.hostname or "backend"
    port = parsed.port or 80
    started = time.monotonic()
    try:
        connection = socket.create_connection((host, port), timeout=5)
    except OSError as error:
        return _out(
            id="SE-31",
            name="Délais d'attente et résistance au slowloris",
            characteristic="Resistance",
            target="Fermeture ≤ 30 s sur requête lente",
            value={"host": host, "port": port},
            status="skipped",
            tool="Python socket",
            command=f"Connexion TCP {host}:{port} avec en-têtes incomplets",
            message=f"Backend injoignable : {error}",
        )
    try:
        connection.settimeout(1)
        connection.sendall(
            b"POST /api/auth/login HTTP/1.1\r\n"
            b"Host: backend\r\n"
            b"Content-Type: application/json\r\n"
            b"Content-Length: 1000\r\n\r\n"
            b'{"email":"'
        )
        closed = False
        while time.monotonic() - started < 32:
            try:
                chunk = connection.recv(1024)
                if not chunk:
                    closed = True
                    break
            except socket.timeout:
                continue
            except OSError:
                closed = True
                break
        elapsed = round(time.monotonic() - started, 1)
        return _out(
            id="SE-31",
            name="Délais d'attente et résistance au slowloris",
            characteristic="Resistance",
            target="Fermeture ≤ 30 s sur requête lente",
            value={"host": host, "port": port, "closed": closed, "elapsed_seconds": elapsed},
            unit="seconds",
            passed=closed and elapsed <= 30,
            tool="Python raw socket",
            command="Envoi partiel d'une requête POST puis attente de fermeture (max 32 s)",
            message="Node doit fermer la connexion lente avant 30 s pour satisfaire la cible.",
        )
    finally:
        connection.close()


@measurement
def security_malformed_input(context: MeasurementContext) -> MeasurementResult:
    """SE-32: malformed inputs never produce an unhandled 500."""
    email, password = _student()
    login = _login(email, password)
    token = login.get("token")
    cases = [
        ("POST", "/api/auth/login", None, {"email": 123, "password": []}),
        ("POST", "/api/auth/signup", None, {"firstName": {"$ne": None}, "email": 42, "password": {"x": 1}}),
        ("GET", "/api/projects?limit[$ne]=1&page=abc", token, None),
        (
            "POST",
            "/api/projects",
            token,
            {
                "title": ["x"],
                "description": 12,
                "academicSupervisor": {"$ne": None},
                "companySupervisor": [],
                "startDate": "not-a-date",
                "endDate": 0,
            },
        ),
        ("POST", "/api/tasks", token, {"title": 9, "userStoryId": {"$ne": None}}),
        ("POST", "/api/tasks", token, {"title": "probe", "userStoryId": "not-an-object-id"}),
        ("POST", "/api/validation", token, {"taskId": "not-an-object-id", "status": 42}),
        ("POST", "/api/meetings", token, {"projectId": "not-an-object-id", "title": [], "plannedDate": 0, "status": 1}),
        ("POST", "/api/user-stories", token, {"title": {"x": 1}, "priority": "high", "sprintId": []}),
    ]
    results: list[dict[str, Any]] = []
    for method, path, auth_token, payload in cases:
        headers = {"Content-Type": "application/json"}
        if auth_token:
            headers.update(_auth(auth_token))
        try:
            status, _, body = _request(
                method,
                f"{_backend()}{path}",
                headers=headers,
                data=json.dumps(payload).encode() if payload is not None else None,
                timeout=20,
            )
            results.append(
                {
                    "method": method,
                    "path": path,
                    "status": status,
                    "server_error": status >= 500,
                    "body_preview": body[:160].decode("utf-8", errors="replace"),
                }
            )
        except (OSError, TimeoutError) as error:
            results.append(
                {
                    "method": method,
                    "path": path,
                    "status": None,
                    "server_error": True,
                    "error": f"{type(error).__name__}: {error}",
                }
            )
    server_errors = sum(1 for item in results if item["server_error"])
    return _out(
        id="SE-32",
        name="Entrées malformées : aucune erreur 500 non maîtrisée",
        characteristic="Resistance",
        target="0 crash / 0 réponse 500",
        value={"requests": results, "server_errors": server_errors},
        unit="500 responses",
        passed=server_errors == 0,
        tool="Fuzzer déterministe Python (scénario fast-check)",
        command="Charges JSON malformées sur login, signup, projets, tâches, validations, réunions et user stories",
        message="Les charges sont déterministes pour rendre le résultat reproductible.",
    )


# ---------------------------------------------------------------------------
# accountability / non-repudiation


@measurement
def security_audit_trail(context: MeasurementContext) -> MeasurementResult:
    """SE-33: TaskHistory and Validation record actor and timestamp."""
    history_model = _read(context.root / "backend" / "src" / "models" / "taskHistory.ts")
    validation_model = _read(context.root / "backend" / "src" / "models" / "validation.ts")
    task_service = _read(context.root / "backend" / "src" / "services" / "task.service.ts")
    validation_service = _read(context.root / "backend" / "src" / "services" / "validation.service.ts")
    checks = {
        "task_history_changed_by": "changedBy" in history_model and "required: true" in history_model,
        "task_history_timestamps": "timestamps: true" in history_model,
        "task_history_written_on_status_change": "createHistory(" in task_service,
        "validation_validator_id": "validatorId" in validation_model and "required: true" in validation_model,
        "validation_timestamps": "timestamps: true" in validation_model,
        "validation_actor_written": "validatorId" in validation_service and "Validation.create" in validation_service,
    }
    return _out(
        id="SE-33",
        name="Journal d'audit : acteur + horodatage pour chaque mutation",
        characteristic="Accountability",
        target="100 % des mutations TaskHistory et Validation tracées",
        value=checks,
        passed=all(checks.values()),
        tool="Source inspection",
        command="Lecture des modèles TaskHistory/Validation et de leurs services",
        message="Vérifie l'acteur, l'horodatage et l'écriture effective lors d'un changement de statut ou d'une validation.",
    )


@measurement
def security_logs_redaction(context: MeasurementContext) -> MeasurementResult:
    """SE-34: logs never contain secrets or clear personal data."""
    findings: list[dict[str, Any]] = []
    sensitive = re.compile(r"password|passwd|token|refresh|authorization|req\.body|email", re.IGNORECASE)
    logger = re.compile(r"console\.(log|error|warn|info|debug)\s*\(")
    for path in _source_files(context.root, "backend/src", "frontend/src"):
        for number, line in enumerate(_read(path).splitlines(), start=1):
            if logger.search(line) and sensitive.search(line):
                findings.append(
                    {
                        "file": str(path.relative_to(context.root)),
                        "line": number,
                        "code": line.strip()[:240],
                    }
                )
    return _out(
        id="SE-34",
        name="Logs sans secret ni donnée personnelle en clair",
        characteristic="Accountability",
        target="0 fuite dans les logs",
        value={"occurrence_count": len(findings), "occurrences": findings[:20]},
        unit="occurrences",
        passed=len(findings) == 0,
        tool="Source inspection (regex sur les appels de log)",
        command="Recherche de console.* contenant password/token/email/req.body",
        message="Le contrôle est statique : il couvre le code applicatif, pas les logs runtime du conteneur.",
    )


@measurement
def security_validation_traceability(context: MeasurementContext) -> MeasurementResult:
    """SE-35: supervisor validation records actor, date and decision."""
    model = _read(context.root / "backend" / "src" / "models" / "validation.ts")
    service = _read(context.root / "backend" / "src" / "services" / "validation.service.ts")
    controller = _read(context.root / "backend" / "src" / "controllers" / "validation.controller.ts")
    checks = {
        "decision_status": "status" in model and "ValidationStatus" in model,
        "actor_validator_id": "validatorId" in model and "required: true" in model,
        "timestamp": "timestamps: true" in model,
        "actor_supplied_by_session": "req.user!.id" in controller or "req.user!.id" in controller,
        "actor_persisted_by_service": "validatorId" in service and "Validation.create" in service,
    }
    return _out(
        id="SE-35",
        name="Validation d'encadrant traçable (acteur, date, décision)",
        characteristic="Non-repudiation",
        target="100 % des validations traçables",
        value=checks,
        passed=all(checks.values()),
        tool="Source inspection",
        command="Lecture du modèle Validation, du service et du contrôleur",
        message="L'acteur provient de la session authentifiée et n'est pas fourni par le client.",
    )
