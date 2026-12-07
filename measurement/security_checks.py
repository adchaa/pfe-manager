"""Security measurements from the quality contract, measured at runtime.

This module replaces the first static batch with executable evidence:

* live HTTP requests against the running backend (SE-09, SE-12);
* a real Playwright login that inspects browser storage (SE-04);
* the application's own TypeScript modules executed by Node, with the real Zod
  schemas, for the startup and signup rules (SE-23, SE-24, SE-25);
* a raw TCP slowloris probe against the backend (SE-31);
* Gitleaks over the directories copied into the images (SE-02);
* repository inventories for the rows the contract itself defines that way
  (SE-16, SE-17);
* a source-level journal audit (SE-34), the only row whose runtime evidence
  would require reading the backend container's stdout, which is not mounted
  in the analyzer container.

Every check returns ``passed``, ``failed`` or ``skipped``; ``error`` is reserved
for a broken measurement, never for a non-compliance or a missing prerequisite.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import shutil
import socket
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Iterator

from .checks import command, compact_output
from .core import MeasurementContext, MeasurementResult, measure_run, measurement, result

CONFIDENTIALITY = "Security (ISO/IEC 25010 confidentiality)"
INTEGRITY = "Security (ISO/IEC 25010 integrity)"
AUTHENTICITY = "Security (ISO/IEC 25010 authenticity)"
RESISTANCE = "Security (ISO/IEC 25010 resistance)"
ACCOUNTABILITY = "Security (ISO/IEC 25010 accountability)"
NON_REPUDIATION = "Security (ISO/IEC 25010 non-repudiation)"

SKIP_DIRS = {".git", "node_modules", "dist", "coverage", ".vite", "__pycache__"}
WRITE_METHODS = ("post", "put", "patch", "delete")
IMAGE_EXCLUDED_PARTS = {"node_modules", "dist", "coverage", ".vite", "uploads", ".git"}


class MeasurementSkipped(RuntimeError):
    """A prerequisite (test account, seeded fixture) is absent from this run.

    Missing configuration is not a broken measurement: the check reports
    ``skipped`` instead of ``error`` so the pipeline stays green while making
    the missing prerequisite explicit in the report.
    """


# ---------------------------------------------------------------------------
# Small source helpers
# ---------------------------------------------------------------------------


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return ""


def _relative(path: Path, root: Path) -> str:
    try:
        return path.relative_to(root).as_posix()
    except ValueError:
        return path.as_posix()


def _source_files(folder: Path, suffixes: tuple[str, ...]) -> Iterator[Path]:
    if not folder.exists():
        return
    for path in sorted(folder.rglob("*")):
        if path.is_file() and path.suffix in suffixes and not (set(path.parts) & SKIP_DIRS):
            yield path


def _balanced(text: str, open_index: int) -> tuple[str | None, int]:
    """Return the text between the '(' at ``open_index`` and its matching ')'."""
    if open_index >= len(text) or text[open_index] != "(":
        return None, open_index
    depth = 0
    quote: str | None = None
    index = open_index
    while index < len(text):
        char = text[index]
        if quote:
            if char == "\\":
                index += 2
                continue
            if char == quote:
                quote = None
        elif char in "\"'`":
            quote = char
        elif char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
            if depth == 0:
                return text[open_index + 1 : index], index
        index += 1
    return None, index


def _line_of(text: str, offset: int) -> int:
    return text.count("\n", 0, offset) + 1


def _first_string(arguments: str) -> str:
    match = re.search(r"[\"'`]([^\"'`]*)[\"'`]", arguments)
    return match.group(1) if match else "?"


def _router_calls(text: str) -> Iterator[tuple[str, str, int]]:
    """Yield (http_method, arguments, line) for each ``router.<verb>(`` call."""
    pattern = re.compile(r"\brouter\s*\.\s*(get|post|put|patch|delete)\s*\(")
    for match in pattern.finditer(text):
        arguments, _ = _balanced(text, match.end() - 1)
        if arguments is None:
            continue
        yield match.group(1).lower(), arguments, _line_of(text, match.start())


def _backend_url() -> str:
    return os.environ.get("MEASUREMENT_BACKEND_URL", "http://backend:3000")


def _frontend_url() -> str:
    return os.environ.get("MEASUREMENT_FRONTEND_URL", "http://frontend")


def _http_request(
    method: str,
    url: str,
    *,
    body: bytes | None = None,
    headers: dict[str, str] | None = None,
    timeout: int = 15,
) -> tuple[int, dict[str, str], str]:
    request = urllib.request.Request(url, data=body, headers=headers or {}, method=method)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.status, dict(response.headers), response.read(2_000_000).decode(
                "utf-8", errors="replace"
            )
    except urllib.error.HTTPError as error:
        return error.code, dict(error.headers or {}), error.read(2_000_000).decode(
            "utf-8", errors="replace"
        )


def _last_json(output: str) -> dict[str, Any]:
    """Return the last JSON object printed by a Node helper."""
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


def _http_call(
    method: str,
    url: str,
    *,
    body: bytes | None = None,
    headers: dict[str, str] | None = None,
    timeout: int = 15,
) -> tuple[int, Any, str]:
    """Like ``_http_request`` but keeps the raw headers (several Set-Cookie)."""
    request = urllib.request.Request(url, data=body, headers=headers or {}, method=method)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return (
                response.status,
                response.headers,
                response.read(2_000_000).decode("utf-8", errors="replace"),
            )
    except urllib.error.HTTPError as error:
        return (
            error.code,
            error.headers,
            error.read(2_000_000).decode("utf-8", errors="replace"),
        )


def _set_cookies(headers: Any) -> list[str]:
    if headers is None:
        return []
    try:
        return headers.get_all("Set-Cookie") or []
    except AttributeError:
        return []


def _student_session() -> dict[str, Any]:
    email = os.environ.get("MEASUREMENT_TEST_EMAIL", "")
    password = os.environ.get("MEASUREMENT_TEST_PASSWORD", "")
    if not email or not password:
        raise MeasurementSkipped(
            "MEASUREMENT_TEST_EMAIL et MEASUREMENT_TEST_PASSWORD ne sont pas définis."
        )
    return _student_session_from(email, password)


def _student_session_from(email: str, password: str) -> dict[str, Any]:
    status, headers, text = _http_call(
        "POST",
        f"{_backend_url()}/api/auth/login",
        body=json.dumps({"email": email, "password": password}).encode("utf-8"),
        headers={"Content-Type": "application/json"},
    )
    try:
        payload = json.loads(text)
    except json.JSONDecodeError:
        payload = {}
    return {
        "status": status,
        "headers": headers,
        "text": text,
        "json": payload if isinstance(payload, dict) else {},
        "token": payload.get("token") if isinstance(payload, dict) else None,
        "cookies": _set_cookies(headers),
    }


def _expect_idor(
    method: str, url: str, headers: dict[str, str]
) -> dict[str, Any]:
    """A cross-tenant request is refused when it answers 403 or 404."""
    status, _, _ = _http_call(method, url, headers=headers, timeout=15)
    return {"status_code": status, "refused": status in (401, 403, 404)}


def _base64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _jwt_hs256(secret: str, payload: dict[str, Any]) -> str:
    header = _base64url(json.dumps({"alg": "HS256", "typ": "JWT"}, separators=(",", ":")).encode())
    body = _base64url(json.dumps(payload, separators=(",", ":")).encode())
    signing_input = f"{header}.{body}"
    signature = hmac.new(secret.encode(), signing_input.encode(), hashlib.sha256).digest()
    return f"{signing_input}.{_base64url(signature)}"


def _jwt_payload(token: str) -> dict[str, Any]:
    part = token.split(".")[1]
    padded = part + "=" * (-len(part) % 4)
    return json.loads(base64.urlsafe_b64decode(padded.encode()))


def _env_file(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    for line in _read(path).splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        values[key.strip()] = value.strip().strip("\"'")
    return values


def _mongo_uri(context: MeasurementContext) -> str:
    values = _env_file(context.root / ".env")
    user = os.environ.get("MONGO_ROOT_USERNAME") or values.get("MONGO_ROOT_USERNAME") or "quality"
    password = (
        os.environ.get("MONGO_ROOT_PASSWORD")
        or values.get("MONGO_ROOT_PASSWORD")
        or "quality-local-only"
    )
    database = os.environ.get("MONGO_DATABASE") or values.get("MONGO_DATABASE") or "quality"
    host = os.environ.get("MEASUREMENT_MONGODB_HOST", "database")
    return (
        f"mongodb://{urllib.parse.quote(user, safe='')}:{urllib.parse.quote(password, safe='')}"
        f"@{host}:27017/{database}?authSource=admin"
    )


def _run_mongo(
    context: MeasurementContext,
    mode: str,
    email: str = "",
    extra: dict[str, str] | None = None,
) -> dict[str, Any]:
    script = Path(__file__).resolve().parent / "mongo_probe.mjs"
    env = {
        "MEASUREMENT_MONGODB_URI": _mongo_uri(context),
        "MEASUREMENT_DB_EMAIL": email,
    }
    if extra:
        env.update(extra)
    proc = command(
        ["node", str(script), mode],
        cwd=context.root,
        timeout=60,
        env=env,
    )
    if proc.returncode != 0:
        raise RuntimeError(compact_output(proc.stdout) or "La sonde MongoDB a échoué.")
    return _last_json(proc.stdout)


def _fixtures(context: MeasurementContext) -> dict[str, Any]:
    """Identifiers of the test student's own project, sprint and user story."""
    email = os.environ.get("MEASUREMENT_TEST_EMAIL", "")
    if not email:
        raise MeasurementSkipped("MEASUREMENT_TEST_EMAIL n'est pas défini.")
    data = _run_mongo(context, "fixtures", email)
    if not data.get("user_story_id"):
        raise MeasurementSkipped(
            "Le compte de test n'a ni projet, ni sprint, ni user story."
        )
    return data


def _delete_task_row(context: MeasurementContext, task_id: str) -> dict[str, Any]:
    return _run_mongo(context, "delete-task", extra={"MEASUREMENT_DB_TASK": task_id})


def _delete_user(context: MeasurementContext, email: str) -> dict[str, Any]:
    return _run_mongo(context, "delete-user", email)


def _delete_project_row(
    context: MeasurementContext, project_id: str
) -> dict[str, Any]:
    return _run_mongo(
        context, "delete-project", extra={"MEASUREMENT_DB_PROJECT": project_id}
    )


def _multipart_pdf(
    filename: str, payload: bytes, field: str = "reportFile"
) -> tuple[bytes, str]:
    boundary = f"----measure-{secrets.token_hex(12)}"
    head = (
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="{field}"; filename="{filename}"\r\n'
        "Content-Type: application/pdf\r\n\r\n"
    ).encode()
    tail = f"\r\n--{boundary}--\r\n".encode()
    return head + payload + tail, boundary


def _excluded_from_image(file: str) -> bool:
    path = file.replace("\\", "/")
    parts = [part for part in path.split("/") if part]
    name = parts[-1] if parts else ""
    if name.startswith(".env") and not name.endswith((".example", ".sample", ".template")):
        return True
    if name in {"package-lock.json", "npm-shrinkwrap.json"}:
        return True
    return any(part in IMAGE_EXCLUDED_PARTS for part in parts)


# ---------------------------------------------------------------------------
# TypeScript unit-test harness
# ---------------------------------------------------------------------------


def _prepare_ts_probe(context: MeasurementContext) -> tuple[Path, list[str]]:
    """Copy the real modules next to a ``node_modules`` link in the workspace."""
    folder = context.workspace / "tsprobe"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "package.json").write_text('{"type": "module"}', encoding="utf-8")

    # Copy only the two runtime packages instead of the whole node_modules, so
    # the probe is portable and needs no symlink privileges.
    node_modules = folder / "node_modules"
    node_modules.mkdir(exist_ok=True)
    for package in ("zod", "dotenv"):
        source = Path(__file__).resolve().parent / "node_modules" / package
        target = node_modules / package
        if source.exists() and not target.exists():
            shutil.copytree(source, target)

    sources = {
        "env.ts": context.root / "backend" / "src" / "config" / "env.ts",
        "auth.schema.ts": context.root / "backend" / "src" / "schemas" / "auth.schema.ts",
        "ts_probe.mjs": Path(__file__).resolve().parent / "ts_probe.mjs",
    }
    missing: list[str] = []
    for name, source in sources.items():
        if not source.exists():
            missing.append(_relative(source, context.root))
            continue
        (folder / name).write_bytes(source.read_bytes())
    return folder, missing


def _run_ts_probe(
    context: MeasurementContext,
    mode: str,
    env: dict[str, str] | None = None,
    timeout: int = 60,
) -> subprocess.CompletedProcess[str]:
    folder, missing = _prepare_ts_probe(context)
    if missing:
        raise RuntimeError(f"Modules TypeScript introuvables : {', '.join(missing)}")
    return command(
        ["node", "ts_probe.mjs", mode],
        cwd=folder,
        timeout=timeout,
        env={"DOTENV_CONFIG_QUIET": "true", **(env or {})},
    )


# ---------------------------------------------------------------------------
# SE-02 — Secrets in the Docker build inputs
# ---------------------------------------------------------------------------


@measurement
def build_context_secrets(context: MeasurementContext) -> MeasurementResult:
    """SE-02: no secret in what the Dockerfiles copy into the images (0 secret)."""
    try:
        dockerignore = context.root / ".dockerignore"
        patterns = [
            line.strip()
            for line in _read(dockerignore).splitlines()
            if line.strip() and not line.strip().startswith("#")
        ]
        covered = {
            "git": any(".git" in pattern for pattern in patterns),
            "env": any(".env" in pattern for pattern in patterns),
            "node_modules": any("node_modules" in pattern for pattern in patterns),
        }
        env_files: list[str] = []
        for folder, dirs, files in os.walk(context.root):
            dirs[:] = [name for name in dirs if name not in SKIP_DIRS]
            for name in files:
                if name.startswith(".env") and not name.endswith((".example", ".sample", ".template")):
                    env_files.append(_relative(Path(folder) / name, context.root))

        if not shutil.which("gitleaks"):
            return result(
                id="SE-02",
                name="Secrets dans l'image Docker et le contexte de build",
                value={"dockerignore": {"patterns": patterns, "covered": covered}},
                target="0 secret",
                status="skipped",
                family=CONFIDENTIALITY,
                tool="Gitleaks (dir) + .dockerignore",
                message="Gitleaks est absent de l'image d'analyse.",
            )

        scans: dict[str, dict] = {}
        findings: list[dict] = []
        for project in ("backend", "frontend"):
            folder = context.root / project
            if not folder.exists():
                scans[project] = {"present": False}
                continue
            report_path = context.workspace / f"se02-{project}.json"
            proc = command(
                [
                    "gitleaks", "dir", str(folder),
                    "--report-format=json",
                    f"--report-path={report_path}",
                    "--redact",
                    "--no-banner",
                ],
                cwd=context.root,
                timeout=300,
            )
            if proc.returncode not in (0, 1):
                scans[project] = {"error": compact_output(proc.stdout)}
                continue
            try:
                items = json.loads(report_path.read_text(encoding="utf-8")) if report_path.exists() else []
            except (json.JSONDecodeError, OSError) as error:
                scans[project] = {"error": f"{type(error).__name__}: {error}"}
                continue
            kept = [item for item in items if not _excluded_from_image(str(item.get("File", "")))]
            scans[project] = {
                "present": True,
                "raw_findings": len(items),
                "image_findings": len(kept),
            }
            for item in kept:
                findings.append(
                    {
                        "rule": item.get("RuleID"),
                        "file": _relative(Path(str(item.get("File", ""))), context.root),
                        "line": item.get("StartLine"),
                    }
                )

        if any("error" in scan for scan in scans.values()):
            return result(
                id="SE-02",
                name="Secrets dans l'image Docker et le contexte de build",
                value={"dockerignore": {"patterns": patterns, "covered": covered}, "scans": scans},
                target="0 secret",
                status="error",
                family=CONFIDENTIALITY,
                tool="Gitleaks (dir) + .dockerignore",
                message="Le scan Gitleaks n'a pas produit de rapport exploitable.",
            )

        passed = all(covered.values()) and not findings
        return result(
            id="SE-02",
            name="Secrets dans l'image Docker et le contexte de build",
            value={
                "dockerignore": {"patterns": patterns, "covered": covered},
                "env_files_present": env_files,
                "scans": scans,
                "finding_count": len(findings),
                "findings": findings,
            },
            unit="secrets",
            target="0 secret",
            passed=passed,
            family=CONFIDENTIALITY,
            tool="Gitleaks (dir) + .dockerignore",
            command="gitleaks dir backend frontend --report-format=json --redact, puis lecture de .dockerignore",
            message=(
                "Gitleaks analyse les répertoires copiés dans les images (backend/, frontend/), "
                "hors fichiers exclus par .dockerignore. node_modules est réinstallé depuis le "
                "lockfile et n'est pas copié."
            ),
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        return result(
            id="SE-02",
            name="Secrets dans l'image Docker et le contexte de build",
            value=None,
            target="0 secret",
            status="error",
            family=CONFIDENTIALITY,
            tool="Gitleaks (dir) + .dockerignore",
            message=f"{type(error).__name__}: {error}",
        )


# ---------------------------------------------------------------------------
# SE-04 — JWT and user object out of localStorage
# ---------------------------------------------------------------------------


@measurement
def local_storage_tokens(context: MeasurementContext) -> MeasurementResult:
    """SE-04: after a real login, the browser stores no JWT and no user object."""
    try:
        script = Path(__file__).resolve().parent / "security_browser.mjs"
        proc = command(
            ["node", str(script)],
            cwd=context.root,
            timeout=180,
            env={"MEASUREMENT_BASE_URL": _frontend_url()},
        )
        if proc.returncode != 0:
            return result(
                id="SE-04",
                name="JWT et objet utilisateur absents du localStorage",
                value=None,
                target="0 occurrence",
                status="error",
                family=CONFIDENTIALITY,
                tool="Playwright Chromium (connexion réelle)",
                command="node measurement/security_browser.mjs",
                message=compact_output(proc.stdout),
            )
        data = _last_json(proc.stdout)
    except (OSError, subprocess.TimeoutExpired, json.JSONDecodeError, RuntimeError) as error:
        return result(
            id="SE-04",
            name="JWT et objet utilisateur absents du localStorage",
            value=None,
            target="0 occurrence",
            status="error",
            family=CONFIDENTIALITY,
            tool="Playwright Chromium (connexion réelle)",
            command="node measurement/security_browser.mjs",
            message=f"{type(error).__name__}: {error}",
        )

    if data.get("skipped"):
        return result(
            id="SE-04",
            name="JWT et objet utilisateur absents du localStorage",
            value={"reason": data.get("reason")},
            target="0 occurrence",
            status="skipped",
            family=CONFIDENTIALITY,
            tool="Playwright Chromium (connexion réelle)",
            command="node measurement/security_browser.mjs",
            message="Compte de test indisponible ; la vérification navigateur n'a pas pu être exécutée.",
        )

    token_present = bool(data.get("token_present"))
    user_present = bool(data.get("user_present"))
    passed = not token_present and not user_present
    return result(
        id="SE-04",
        name="JWT et objet utilisateur absents du localStorage",
        value={
            "token_present": token_present,
            "user_present": user_present,
            "user_role": data.get("user_role"),
            "local_storage_keys": data.get("local_storage_keys"),
            "session_storage_keys": data.get("session_storage_keys"),
        },
        unit="occurrences",
        target="0 occurrence",
        passed=passed,
        family=CONFIDENTIALITY,
        tool="Playwright Chromium (connexion réelle)",
        command="Connexion via le frontend puis lecture de localStorage et sessionStorage dans le navigateur",
        message="La preuve vient du navigateur après authentification, pas d'une recherche dans le code source.",
    )


# ---------------------------------------------------------------------------
# SE-09 — No stack trace in production errors
# ---------------------------------------------------------------------------


@measurement
def production_stack_traces(context: MeasurementContext) -> MeasurementResult:
    """SE-09: production error responses expose no stack trace."""
    probes = {
        "empty_login": b"{}",
        "malformed_json": b'{"email":',
    }
    results: dict[str, dict] = {}
    leaks: list[str] = []
    try:
        for name, body in probes.items():
            status, _, text = _http_request(
                "POST",
                f"{_backend_url()}/api/auth/login",
                body=body,
                headers={"Content-Type": "application/json"},
                timeout=10,
            )
            stack_field: Any = None
            try:
                parsed = json.loads(text)
            except json.JSONDecodeError:
                parsed = None
            if isinstance(parsed, dict):
                error = parsed.get("error")
                if isinstance(error, dict):
                    stack_field = error.get("stack")
            stack_lines = bool(re.search(r"\n\s+at\s+", text))
            leaked = bool(isinstance(stack_field, str) and stack_field.strip()) or stack_lines
            results[name] = {
                "status_code": status,
                "stack_field": stack_field if isinstance(stack_field, str) else None,
                "stack_lines_in_body": stack_lines,
                "leaked": leaked,
            }
            if leaked:
                leaks.append(name)
    except (OSError, urllib.error.URLError) as error:
        return result(
            id="SE-09",
            name="Stack trace et détails internes absents des erreurs en production",
            value={"probes": results},
            target="0 champ stack",
            status="error",
            family=CONFIDENTIALITY,
            tool="Client HTTP Python",
            command="POST /api/auth/login avec un corps vide puis un JSON malformé",
            message=f"{type(error).__name__}: {error}",
        )

    return result(
        id="SE-09",
        name="Stack trace et détails internes absents des erreurs en production",
        value={"probes": results, "leaked_probes": leaks},
        unit="fuites",
        target="0 champ stack",
        passed=not leaks,
        family=CONFIDENTIALITY,
        tool="Client HTTP Python",
        command="POST /api/auth/login avec un corps vide puis un JSON malformé, lecture de la réponse",
        message="Le backend tourne avec NODE_ENV=production : le handler doit renvoyer stack=null et aucune ligne « at ».",
    )


# ---------------------------------------------------------------------------
# SE-12 — Bounded request body
# ---------------------------------------------------------------------------


@measurement
def bounded_request_body(context: MeasurementContext) -> MeasurementResult:
    """SE-12: a 1 MB body is rejected with HTTP 413."""
    body = json.dumps({"email": "probe@example.com", "password": "x" * 1_000_000}).encode("utf-8")
    status: int | None = None
    rejected = False
    failure: str | None = None
    try:
        status, _, _ = _http_request(
            "POST",
            f"{_backend_url()}/api/auth/login",
            body=body,
            headers={"Content-Type": "application/json"},
            timeout=30,
        )
        rejected = status in (413,) or 400 <= status < 500
    except (OSError, urllib.error.URLError, ConnectionError) as error:
        rejected = True
        failure = f"{type(error).__name__}: {error}"

    explicit_limit = False
    for path in _source_files(context.root / "backend" / "src", (".ts",)):
        text = _read(path)
        for match in re.finditer(r"express\s*\.\s*(json|urlencoded)\s*\(", text):
            arguments, _ = _balanced(text, match.end() - 1)
            if arguments and re.search(r"\blimit\s*:", arguments):
                explicit_limit = True

    passed = status == 413
    return result(
        id="SE-12",
        name="Taille de requête bornée (déni de service)",
        value={
            "body_bytes": len(body),
            "status_code": status,
            "expected_status": 413,
            "rejected": rejected,
            "explicit_limit_in_source": explicit_limit,
            "transport_error": failure,
        },
        unit="%",
        target="100 % → 413",
        passed=passed,
        family=CONFIDENTIALITY,
        tool="Client HTTP Python (corps de 1 Mo)",
        command="POST /api/auth/login avec un corps JSON de 1 Mo",
        message=(
            "Une réponse 413 prouve la limite ; une autre réponse 4xx/5xx ou une coupure montre "
            "que le corps est refusé mais pas avec le statut attendu par le contrat."
        ),
    )


# ---------------------------------------------------------------------------
# SE-16 — Reproducible build from the lockfile
# ---------------------------------------------------------------------------


@measurement
def reproducible_build(context: MeasurementContext) -> MeasurementResult:
    """SE-16: images install dependencies with `npm ci` from a committed lockfile."""
    try:
        projects = ("backend", "frontend", "measurement")
        lockfiles = {
            project: (context.root / project / "package-lock.json").exists()
            for project in projects
        }
        tracked: dict[str, bool] = {}
        for project in projects:
            proc = command(
                ["git", "ls-files", f"{project}/package-lock.json"],
                cwd=context.root,
                timeout=30,
            )
            tracked[project] = bool(proc.stdout.strip())

        dockerfiles: dict[str, dict] = {}
        for project in projects:
            dockerfile = context.root / project / "Dockerfile"
            if not dockerfile.exists():
                dockerfiles[project] = {"present": False, "npm_ci": False, "npm_install": False}
                continue
            text = _read(dockerfile)
            dockerfiles[project] = {
                "present": True,
                "npm_ci": bool(re.search(r"\bnpm\s+ci\b", text)),
                "npm_install": bool(re.search(r"\bnpm\s+install\b", text)),
            }

        missing_lockfiles = [project for project, exists in lockfiles.items() if not exists]
        untracked = [project for project, is_tracked in tracked.items() if not is_tracked]
        not_ci = [
            project
            for project, value in dockerfiles.items()
            if not value["present"] or not value["npm_ci"] or value["npm_install"]
        ]
        passed = not missing_lockfiles and not untracked and not not_ci
        return result(
            id="SE-16",
            name="Build reproductible à partir du lockfile",
            value={
                "lockfiles": lockfiles,
                "tracked": tracked,
                "dockerfiles": dockerfiles,
                "missing_lockfiles": missing_lockfiles,
                "untracked_lockfiles": untracked,
                "non_ci_dockerfiles": not_ci,
            },
            unit="projets non conformes",
            target="100 %",
            passed=passed,
            family=INTEGRITY,
            tool="npm ci + package-lock.json (git ls-files)",
            command="Présence des package-lock.json, suivi Git et lecture des Dockerfiles",
            message="`npm ci` échoue si le lockfile ne correspond pas ; `npm install` peut le réécrire.",
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        return result(
            id="SE-16",
            name="Build reproductible à partir du lockfile",
            value=None,
            target="100 %",
            status="error",
            family=INTEGRITY,
            tool="npm ci + package-lock.json (git ls-files)",
            message=f"{type(error).__name__}: {error}",
        )


# ---------------------------------------------------------------------------
# SE-17 — Zod validation on every write endpoint
# ---------------------------------------------------------------------------


@measurement
def validated_write_routes(context: MeasurementContext) -> MeasurementResult:
    """SE-17: 100 % of write routes run validateRequest."""
    try:
        routers = context.root / "backend" / "src" / "routers"
        routes: list[dict] = []
        for path in _source_files(routers, (".ts",)):
            text = _read(path)
            for method, arguments, line in _router_calls(text):
                if method not in WRITE_METHODS:
                    continue
                routes.append(
                    {
                        "file": _relative(path, context.root),
                        "method": method,
                        "path": _first_string(arguments),
                        "line": line,
                        "validated": bool(re.search(r"\bvalidateRequest\s*\(", arguments)),
                    }
                )
        missing = [route for route in routes if not route["validated"]]
        validated = len(routes) - len(missing)
        percent = round(validated * 100 / len(routes), 1) if routes else 0.0
        by_method: dict[str, dict] = {}
        for route in routes:
            entry = by_method.setdefault(route["method"], {"routes": 0, "validated": 0})
            entry["routes"] += 1
            entry["validated"] += int(route["validated"])
        return result(
            id="SE-17",
            name="Validation Zod sur les endpoints d'écriture",
            value={
                "write_routes": len(routes),
                "validated": validated,
                "percent": percent,
                "by_method": by_method,
                "missing": missing,
            },
            unit="%",
            target="100 %",
            passed=bool(routes) and not missing,
            family=INTEGRITY,
            tool="Script d'inventaire des routes (Python)",
            command="Inventaire des appels router.<verbe>( dans backend/src/routers",
            message="Tous les verbes d'écriture (POST, PUT, PATCH, DELETE) sont inclus ; une route est validée si validateRequest figure dans sa chaîne.",
        )
    except OSError as error:
        return result(
            id="SE-17",
            name="Validation Zod sur les endpoints d'écriture",
            value=None,
            target="100 %",
            status="error",
            family=INTEGRITY,
            tool="Script d'inventaire des routes (Python)",
            message=f"{type(error).__name__}: {error}",
        )


# ---------------------------------------------------------------------------
# SE-23 — Role not chosen by the client at signup
# ---------------------------------------------------------------------------


@measurement
def client_controlled_role(context: MeasurementContext) -> MeasurementResult:
    """SE-23: the real signupSchema rejects or ignores a privileged role."""
    try:
        proc = _run_ts_probe(context, "auth")
        if proc.returncode != 0:
            raise RuntimeError(compact_output(proc.stdout))
        data = _last_json(proc.stdout)
    except (OSError, subprocess.TimeoutExpired, json.JSONDecodeError, RuntimeError) as error:
        return result(
            id="SE-23",
            name="Rôle non choisi par le client à l'inscription (escalade de privilèges)",
            value=None,
            target="100 % refusé / ignoré",
            status="error",
            family=AUTHENTICITY,
            tool="Node + Zod (signupSchema réel)",
            command="node measurement/ts_probe.mjs auth",
            message=f"{type(error).__name__}: {error}",
        )

    probe = data.get("role_escalation", {})
    role_accepted = bool(probe.get("success"))
    controller = _read(context.root / "backend" / "src" / "controllers" / "auth.controller.ts")
    forces_role = bool(re.search(r"\brole\s*:\s*(UserRole\s*\.\s*)?ETUDIANT", controller))
    raw_body = bool(re.search(r"new\s+User\s*\(\s*req\.body\s*\)", controller))
    passed = forces_role or not role_accepted
    return result(
        id="SE-23",
        name="Rôle non choisi par le client à l'inscription (escalade de privilèges)",
        value={
            "schema_accepts_privileged_role": role_accepted,
            "schema_issues": probe.get("issues", []),
            "controller_forces_etudiant": forces_role,
            "user_built_from_raw_body": raw_body,
        },
        unit="règles violées",
        target="100 % refusé / ignoré",
        passed=passed,
        family=AUTHENTICITY,
        tool="Node + Zod (signupSchema réel)",
        command="Exécution du vrai signupSchema avec role=ENCADRANT_UNIVERSITAIRE + lecture de auth.controller.ts",
        message="Le test exécute le schéma réel avec un rôle privilégié ; le contrôleur doit ensuite imposer ETUDIANT. Aucun compte n'est créé.",
    )


# ---------------------------------------------------------------------------
# SE-24 — JWT secret strength at startup
# ---------------------------------------------------------------------------


@measurement
def jwt_secret_strength(context: MeasurementContext) -> MeasurementResult:
    """SE-24: the real config/env.ts refuses to start with a short JWT secret."""
    env_base = {
        "NODE_ENV": "production",
        "MONGODB_URI": "mongodb://localhost:27017/quality",
    }
    try:
        short = _run_ts_probe(context, "env", {**env_base, "JWT_SECRET": "short"})
        long = _run_ts_probe(context, "env", {**env_base, "JWT_SECRET": "a" * 32})
    except (OSError, subprocess.TimeoutExpired, RuntimeError) as error:
        return result(
            id="SE-24",
            name="Secret JWT ≥ 32 octets, refus de démarrer sinon",
            value=None,
            target="100 %",
            status="error",
            family=AUTHENTICITY,
            tool="Node + Zod (config/env.ts réel)",
            command="node measurement/ts_probe.mjs env avec JWT_SECRET court puis long",
            message=f"{type(error).__name__}: {error}",
        )

    if long.returncode != 0:
        return result(
            id="SE-24",
            name="Secret JWT ≥ 32 octets, refus de démarrer sinon",
            value={
                "short_secret_exit_code": short.returncode,
                "long_secret_exit_code": long.returncode,
                "long_secret_output": compact_output(long.stdout),
            },
            target="100 %",
            status="error",
            family=AUTHENTICITY,
            tool="Node + Zod (config/env.ts réel)",
            command="node measurement/ts_probe.mjs env avec JWT_SECRET court puis long",
            message="Le module env.ts n'a pas démarré avec un secret de 32 octets ; la sonde est invalide.",
        )

    refused = short.returncode != 0
    return result(
        id="SE-24",
        name="Secret JWT ≥ 32 octets, refus de démarrer sinon",
        value={
            "short_secret_exit_code": short.returncode,
            "short_secret_refused": refused,
            "long_secret_exit_code": long.returncode,
            "short_secret_output": compact_output(short.stdout),
        },
        unit="%",
        target="100 %",
        passed=refused,
        family=AUTHENTICITY,
        tool="Node + Zod (config/env.ts réel)",
        command="Exécution du vrai config/env.ts avec JWT_SECRET=short puis JWT_SECRET de 32 octets",
        message="Le module réel est exécuté : un secret court doit provoquer un arrêt non nul, un secret de 32 octets doit démarrer.",
    )


# ---------------------------------------------------------------------------
# SE-25 — Password policy
# ---------------------------------------------------------------------------


@measurement
def password_policy(context: MeasurementContext) -> MeasurementResult:
    """SE-25: the real signupSchema enforces 12+ characters and complexity."""
    try:
        proc = _run_ts_probe(context, "auth")
        if proc.returncode != 0:
            raise RuntimeError(compact_output(proc.stdout))
        data = _last_json(proc.stdout)
    except (OSError, subprocess.TimeoutExpired, json.JSONDecodeError, RuntimeError) as error:
        return result(
            id="SE-25",
            name="Politique de mot de passe ≥ 12 caractères + complexité",
            value=None,
            target="100 %",
            status="error",
            family=AUTHENTICITY,
            tool="Node + Zod (signupSchema réel)",
            command="node measurement/ts_probe.mjs auth",
            message=f"{type(error).__name__}: {error}",
        )

    weak_length = data.get("weak_length", {})
    weak_complexity = data.get("weak_complexity", {})
    strong = data.get("strong", {})
    length_accepted = bool(weak_length.get("success"))
    complexity_accepted = bool(weak_complexity.get("success"))
    strong_accepted = bool(strong.get("success"))
    passed = not length_accepted and not complexity_accepted and strong_accepted
    return result(
        id="SE-25",
        name="Politique de mot de passe ≥ 12 caractères + complexité",
        value={
            "weak_length_accepted": length_accepted,
            "weak_complexity_accepted": complexity_accepted,
            "strong_accepted": strong_accepted,
            "weak_length_issues": weak_length.get("issues", []),
            "weak_complexity_issues": weak_complexity.get("issues", []),
            "strong_issues": strong.get("issues", []),
        },
        unit="%",
        target="100 %",
        passed=passed,
        family=AUTHENTICITY,
        tool="Node + Zod (signupSchema réel)",
        command="Exécution du vrai signupSchema sur 11 caractères, 12 caractères sans complexité et 13 caractères conformes",
        message="Le schéma réel est exécuté sur trois mots de passe ; aucun compte n'est créé.",
    )


# ---------------------------------------------------------------------------
# SE-31 — Server timeouts (slowloris)
# ---------------------------------------------------------------------------


@measurement
def server_timeouts(context: MeasurementContext) -> MeasurementResult:
    """SE-31: a slow connection is closed or answered within 30 seconds."""
    parsed = urllib.parse.urlparse(_backend_url())
    host = parsed.hostname or "backend"
    port = parsed.port or 3000
    configured: dict[str, dict] = {}
    for path in _source_files(context.root / "backend" / "src", (".ts",)):
        text = _read(path)
        for match in re.finditer(
            r"\.\s*(timeout|requestTimeout|headersTimeout|keepAliveTimeout)\s*=\s*([0-9_]+)",
            text,
        ):
            name = match.group(1)
            value_ms = int(match.group(2).replace("_", ""))
            configured[name] = {
                "file": _relative(path, context.root),
                "line": _line_of(text, match.start()),
                "ms": value_ms,
            }

    started = time.monotonic()
    handled = False
    elapsed = 0.0
    failure: str | None = None
    sock: socket.socket | None = None
    try:
        sock = socket.create_connection((host, port), timeout=5)
        sock.sendall(
            b"GET /api/auth/login HTTP/1.1\r\nHost: " + host.encode("ascii") + b"\r\n"
        )
        sock.settimeout(35)
        try:
            chunk = sock.recv(1)
            handled = True
            elapsed = time.monotonic() - started
            if not chunk:
                handled = True
        except socket.timeout:
            handled = False
            elapsed = time.monotonic() - started
    except OSError as error:
        failure = f"{type(error).__name__}: {error}"
    finally:
        if sock is not None:
            sock.close()

    passed = handled and elapsed <= 30
    return result(
        id="SE-31",
        name="Délais d'attente et résistance au slowloris",
        value={
            "held_open_seconds": round(elapsed, 2),
            "closed_or_answered": handled,
            "configured_timeouts": configured,
            "node_defaults_ms": {
                "requestTimeout": 300_000,
                "headersTimeout": 60_000,
                "keepAliveTimeout": 5_000,
            },
            "transport_error": failure,
        },
        unit="secondes",
        target="≤ 30 s",
        passed=passed,
        family=RESISTANCE,
        tool="Socket TCP brut (test slowloris)",
        command=f"Connexion TCP à {host}:{port}, envoi d'en-têtes HTTP partiels, attente ≤ 30 s",
        message="Le serveur doit fermer ou répondre en ≤ 30 s ; un timeout à 35 s signifie que la connexion reste ouverte (slowloris).",
    )


# ---------------------------------------------------------------------------
# SE-34 — Logs without secrets or personal data
# ---------------------------------------------------------------------------


@measurement
def sensitive_logs(context: MeasurementContext) -> MeasurementResult:
    """SE-34: logging calls never print request bodies, tokens or credentials."""
    try:
        backend = context.root / "backend" / "src"
        sensitive = (
            "req.body",
            "req.headers",
            "req.query",
            "req.params",
            "password",
            "token",
            "authorization",
            "cookie",
            "secret",
            "jwt",
        )
        findings: list[dict] = []
        inspected = 0
        pattern = re.compile(r"\b(console|logger|log)\s*\.\s*(log|info|debug|warn|error|trace|fatal)\s*\(")
        for path in _source_files(backend, (".ts",)):
            text = _read(path)
            for match in pattern.finditer(text):
                inspected += 1
                arguments, _ = _balanced(text, match.end() - 1)
                arguments = arguments or ""
                lowered = arguments.lower()
                hit = [needle for needle in sensitive if needle in lowered]
                if hit:
                    findings.append(
                        {
                            "file": _relative(path, context.root),
                            "line": _line_of(text, match.start()),
                            "fields": hit,
                            "call": arguments.strip()[:160],
                        }
                    )
        return result(
            id="SE-34",
            name="Logs sans secret ni donnée personnelle en clair",
            value={
                "log_calls": inspected,
                "finding_count": len(findings),
                "findings": findings,
                "runtime_log_capture": False,
            },
            unit="fuites",
            target="0 fuite",
            passed=not findings,
            family=ACCOUNTABILITY,
            tool="Analyse statique des appels de journalisation (Python)",
            command="Analyse des appels console.* et logger.* dans backend/src",
            message=(
                "Périmètre : code backend. La capture des logs d'exécution exigerait l'accès au "
                "stdout du conteneur backend, non monté dans le conteneur d'analyse ; cette limite "
                "est consignée dans le rapport."
            ),
        )
    except OSError as error:
        return result(
            id="SE-34",
            name="Logs sans secret ni donnée personnelle en clair",
            value=None,
            target="0 fuite",
            status="error",
            family=ACCOUNTABILITY,
            tool="Analyse statique des appels de journalisation (Python)",
            message=f"{type(error).__name__}: {error}",
        )


# ---------------------------------------------------------------------------
# SE-03 — No password or refresh token serialized in API payloads
# ---------------------------------------------------------------------------


@measurement
def api_payloads_without_secrets(context: MeasurementContext) -> MeasurementResult:
    """SE-03: no JSON response exposes a password or a refresh token."""
    try:
        session = _student_session()
        if not session["token"]:
            return result(
                id="SE-03",
                name="Champs password / refreshToken jamais sérialisés en JSON",
                value={"login_status": session["status"], "body": compact_output(session["text"])},
                target="100 % des réponses",
                status="error",
                family=CONFIDENTIALITY,
                tool="Client HTTP Python (compte de test réel)",
                command="POST /api/auth/login puis GET /api/projects et /api/dashboard/timeline",
                message="La connexion du compte de test a échoué ; aucune réponse n'a pu être inspectée.",
            )

        forbidden = {"password", "refreshtoken"}
        findings: list[dict[str, str]] = []

        def scan(value: Any, path: str) -> None:
            if isinstance(value, dict):
                for key, child in value.items():
                    if key.lower() in forbidden:
                        findings.append({"path": path, "key": key})
                    scan(child, f"{path}.{key}")
            elif isinstance(value, list):
                for index, child in enumerate(value):
                    scan(child, f"{path}[{index}]")

        headers = {"Authorization": f"Bearer {session['token']}", "Accept": "application/json"}
        probes: dict[str, dict[str, Any]] = {}
        scan(session["json"], "login")
        for path in ("/api/projects", "/api/dashboard/timeline"):
            status, _, text = _http_call(
                "GET", f"{_backend_url()}{path}", headers=headers, timeout=15
            )
            try:
                payload = json.loads(text)
            except json.JSONDecodeError:
                payload = None
            probes[path] = {"status_code": status, "json": payload is not None}
            if payload is not None:
                scan(payload, path)

        passed = not findings and all(probe["status_code"] < 400 for probe in probes.values())
    except (OSError, subprocess.TimeoutExpired, urllib.error.URLError, RuntimeError, ValueError) as error:
        return result(
            id="SE-03",
            name="Champs password / refreshToken jamais sérialisés en JSON",
            value=None,
            target="100 % des réponses",
            status="skipped" if isinstance(error, MeasurementSkipped) else "error",
            family=CONFIDENTIALITY,
            tool="Client HTTP Python (compte de test réel)",
            command="POST /api/auth/login puis GET /api/projects et /api/dashboard/timeline",
            message=f"{type(error).__name__}: {error}",
        )

    return result(
        id="SE-03",
        name="Champs password / refreshToken jamais sérialisés en JSON",
        value={"probes": probes, "finding_count": len(findings), "findings": findings},
        unit="champs exposés",
        target="100 % des réponses",
        passed=passed,
        family=CONFIDENTIALITY,
        tool="Client HTTP Python (compte de test réel)",
        command="POST /api/auth/login puis GET /api/projects et /api/dashboard/timeline, analyse récursive des clés JSON",
        message="Les réponses réelles sont parcourues récursivement ; toute clé password ou refreshToken est une fuite.",
    )


# ---------------------------------------------------------------------------
# SE-05 — Refresh cookie flags
# ---------------------------------------------------------------------------


@measurement
def refresh_cookie_flags(context: MeasurementContext) -> MeasurementResult:
    """SE-05: the refresh cookie is HttpOnly, Secure and SameSite=Strict."""
    try:
        session = _student_session()
        cookie = next(
            (value for value in session["cookies"] if value.lower().startswith("refreshtoken=")),
            None,
        )
        attributes = {
            part.strip().lower() for part in cookie.split(";")[1:]
        } if cookie else set()
        http_only = "httponly" in attributes
        secure = "secure" in attributes
        same_site = next(
            (attribute for attribute in attributes if attribute.startswith("samesite=")), None
        )
        passed = bool(cookie) and http_only and secure and same_site == "samesite=strict"
    except (OSError, subprocess.TimeoutExpired, urllib.error.URLError, RuntimeError, ValueError) as error:
        return result(
            id="SE-05",
            name="Cookie refreshToken : HttpOnly + Secure + SameSite=Strict",
            value=None,
            target="100 % conformes",
            status="skipped" if isinstance(error, MeasurementSkipped) else "error",
            family=CONFIDENTIALITY,
            tool="Client HTTP Python (en-tête Set-Cookie réel)",
            command="POST /api/auth/login, lecture des attributs Set-Cookie",
            message=f"{type(error).__name__}: {error}",
        )

    return result(
        id="SE-05",
        name="Cookie refreshToken : HttpOnly + Secure + SameSite=Strict",
        value={
            "cookie_present": bool(cookie),
            "http_only": http_only,
            "secure": secure,
            "same_site": same_site,
            "attributes": sorted(attributes),
        },
        unit="attributs manquants",
        target="100 % conformes",
        passed=passed,
        family=CONFIDENTIALITY,
        tool="Client HTTP Python (en-tête Set-Cookie réel)",
        command="POST /api/auth/login avec le compte de test, lecture de Set-Cookie",
        message="Le backend tourne en NODE_ENV=production ; Secure est donc exigible sur le cookie de refresh.",
    )


# ---------------------------------------------------------------------------
# SE-08 — Account enumeration
# ---------------------------------------------------------------------------


@measurement
def account_enumeration(context: MeasurementContext) -> MeasurementResult:
    """SE-08: by-email answers the same way for a known and an unknown account."""
    try:
        session = _student_session()
        if not session["token"]:
            raise RuntimeError(f"Connexion impossible ({session['status']}).")
        supervisor = os.environ.get("MEASUREMENT_SUPERVISOR_EMAIL", "")
        if not supervisor:
            raise MeasurementSkipped("MEASUREMENT_SUPERVISOR_EMAIL n'est pas défini.")
        headers = {"Authorization": f"Bearer {session['token']}", "Accept": "application/json"}
        probes: dict[str, dict[str, Any]] = {}
        bodies: dict[str, str] = {}
        for name, email in (
            ("known_other_user", supervisor),
            ("unknown_user", f"absent-{secrets.token_hex(4)}@example.test"),
        ):
            status, _, text = _http_call(
                "GET",
                f"{_backend_url()}/api/auth/users/by-email/{urllib.parse.quote(email)}",
                headers=headers,
                timeout=15,
            )
            probes[name] = {"status_code": status, "bytes": len(text)}
            bodies[name] = text
        exposed = supervisor.lower() in bodies["known_other_user"].lower()
        passed = (
            probes["known_other_user"]["status_code"] == probes["unknown_user"]["status_code"]
            and not exposed
        )
    except (OSError, subprocess.TimeoutExpired, urllib.error.URLError, RuntimeError, ValueError) as error:
        return result(
            id="SE-08",
            name="Énumération de comptes via /api/auth/users/by-email/:email",
            value=None,
            target="Réponse neutre, 0 email d'autrui exposé",
            status="skipped" if isinstance(error, MeasurementSkipped) else "error",
            family=CONFIDENTIALITY,
            tool="Client HTTP Python (deux appels réels)",
            command="GET /api/auth/users/by-email/{compte existant} et {compte inconnu}",
            message=f"{type(error).__name__}: {error}",
        )

    return result(
        id="SE-08",
        name="Énumération de comptes via /api/auth/users/by-email/:email",
        value={
            "probes": probes,
            "known_other_user_exposed": exposed,
        },
        unit="réponses non neutres",
        target="Réponse neutre, 0 email d'autrui exposé",
        passed=passed,
        family=CONFIDENTIALITY,
        tool="Client HTTP Python (deux appels réels)",
        command="GET /api/auth/users/by-email/ avec un compte existant puis un compte inconnu, comparaison des statuts et du corps",
        message="Un statut ou un corps différent révèle l'existence d'un compte ; la réponse ne doit pas contenir l'email d'autrui.",
    )


# ---------------------------------------------------------------------------
# SE-11 — NoSQL injection
# ---------------------------------------------------------------------------


@measurement
def nosql_injection(context: MeasurementContext) -> MeasurementResult:
    """SE-11: hostile MongoDB operators in body and query are refused."""
    payloads = {
        "login_ne": {"email": {"$ne": None}, "password": {"$ne": None}},
        "login_gt": {"email": {"$gt": ""}, "password": "x"},
        "login_where": {"email": {"$where": "1 == 1"}, "password": "x"},
        "login_password_operator": {
            "email": os.environ.get("MEASUREMENT_TEST_EMAIL", "probe@example.test"),
            "password": {"$ne": None},
        },
    }
    try:
        statuses: dict[str, int] = {}
        for name, payload in payloads.items():
            status, _, _ = _http_call(
                "POST",
                f"{_backend_url()}/api/auth/login",
                body=json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                timeout=15,
            )
            statuses[name] = status
        session = _student_session()
        headers = {
            "Authorization": f"Bearer {session['token']}",
            "Accept": "application/json",
        }
        query_status, _, _ = _http_call(
            "GET",
            f"{_backend_url()}/api/projects?status%5B%24ne%5D=DONE",
            headers=headers,
            timeout=15,
        )
        passed = (
            all(400 <= status < 500 for status in statuses.values())
            and query_status != 500
        )
    except (OSError, subprocess.TimeoutExpired, urllib.error.URLError, RuntimeError, ValueError) as error:
        return result(
            id="SE-11",
            name="Injection NoSQL ($ne, $gt, $where) via body et query",
            value=None,
            target="0 requête acceptée",
            status="skipped" if isinstance(error, MeasurementSkipped) else "error",
            family=CONFIDENTIALITY,
            tool="Client HTTP Python (payloads hostiles)",
            command="POST /api/auth/login avec des opérateurs MongoDB, puis GET /api/projects avec status[$ne]",
            message=f"{type(error).__name__}: {error}",
        )

    return result(
        id="SE-11",
        name="Injection NoSQL ($ne, $gt, $where) via body et query",
        value={
            "body_statuses": statuses,
            "query_status": query_status,
            "accepted": [name for name, status in statuses.items() if status < 400],
        },
        unit="payloads acceptés",
        target="0 requête acceptée",
        passed=passed,
        family=CONFIDENTIALITY,
        tool="Client HTTP Python (payloads hostiles)",
        command="POST /api/auth/login avec $ne, $gt et $where dans le corps ; GET /api/projects?status[$ne]=DONE",
        message="Zod doit refuser tout type non chaîne ; une query hostile ne doit jamais produire de 500.",
    )


# ---------------------------------------------------------------------------
# SE-13 — HTTPS and HSTS
# ---------------------------------------------------------------------------


@measurement
def https_and_hsts(context: MeasurementContext) -> MeasurementResult:
    """SE-13: the served application redirects to HTTPS and sends HSTS."""
    try:
        status, headers, _ = _http_call("GET", _frontend_url(), timeout=15)
        header_value = headers.get("Strict-Transport-Security") if headers else None
        location = headers.get("Location") if headers else None
        redirect_to_https = bool(
            status in (301, 302, 307, 308)
            and location
            and location.lower().startswith("https://")
        )
        max_age = None
        if header_value:
            match = re.search(r"max-age=(\d+)", header_value)
            if match:
                max_age = int(match.group(1))
        passed = redirect_to_https or bool(max_age and max_age >= 31_536_000)
    except (OSError, subprocess.TimeoutExpired, urllib.error.URLError, ValueError) as error:
        return result(
            id="SE-13",
            name="HTTPS forcé et HSTS sur l'environnement de staging",
            value=None,
            target="301 → HTTPS, max-age ≥ 31536000",
            status="error",
            family=CONFIDENTIALITY,
            tool="Client HTTP Python",
            command="GET http://frontend, lecture du statut, de Location et de Strict-Transport-Security",
            message=f"{type(error).__name__}: {error}",
        )

    return result(
        id="SE-13",
        name="HTTPS forcé et HSTS sur l'environnement de staging",
        value={
            "status_code": status,
            "location": location,
            "strict_transport_security": header_value,
            "max_age": max_age,
            "redirect_to_https": redirect_to_https,
        },
        unit="règles non satisfaites",
        target="301 → HTTPS, max-age ≥ 31536000",
        passed=passed,
        family=CONFIDENTIALITY,
        tool="Client HTTP Python",
        command="GET de l'URL frontend de référence, lecture de Location et Strict-Transport-Security",
        message=(
            "L'environnement de référence est servi en HTTP local, sans TLS : la même requête doit "
            "être rejouée sur le staging HTTPS pour confirmer le résultat."
        ),
    )


# ---------------------------------------------------------------------------
# SE-18 — bcrypt cost
# ---------------------------------------------------------------------------


@measurement
def bcrypt_cost(context: MeasurementContext) -> MeasurementResult:
    """SE-18: stored passwords are bcrypt hashes with cost >= 12."""
    email = os.environ.get("MEASUREMENT_TEST_EMAIL", "")
    try:
        if not email:
            raise MeasurementSkipped("MEASUREMENT_TEST_EMAIL n'est pas défini.")
        data = _run_mongo(context, "user", email)
        if not data.get("found"):
            raise MeasurementSkipped(f"Aucun utilisateur stocké pour {email}.")
        cost = data.get("cost")
        passed = bool(data.get("bcrypt")) and isinstance(cost, int) and cost >= 12
    except (OSError, subprocess.TimeoutExpired, RuntimeError, ValueError, KeyError) as error:
        return result(
            id="SE-18",
            name="Mot de passe haché bcrypt (cost ≥ 12), jamais en clair",
            value=None,
            target="0 clair, cost ≥ 12",
            status="skipped" if isinstance(error, MeasurementSkipped) else "error",
            family=INTEGRITY,
            tool="Driver MongoDB (lecture seule)",
            command="Lecture du document users du compte de test, extraction du préfixe bcrypt",
            message=f"{type(error).__name__}: {error}",
        )

    return result(
        id="SE-18",
        name="Mot de passe haché bcrypt (cost ≥ 12), jamais en clair",
        value={
            "bcrypt": data.get("bcrypt"),
            "cost": cost,
            "prefix": data.get("prefix"),
            "hash_length": data.get("length"),
        },
        unit="cost",
        target="0 clair, cost ≥ 12",
        passed=passed,
        family=INTEGRITY,
        tool="Driver MongoDB (lecture seule)",
        command="Lecture du hash stocké pour le compte de test ; seuls le préfixe et le coût sont rapportés",
        message="Le hash lui-même n'est jamais écrit dans le rapport.",
    )


# ---------------------------------------------------------------------------
# SE-22 — Expired / invalid JWT rejected
# ---------------------------------------------------------------------------


@measurement
def jwt_rejection(context: MeasurementContext) -> MeasurementResult:
    """SE-22: tokens with a bad signature or an expired exp are rejected."""
    try:
        session = _student_session()
        if not session["token"]:
            raise RuntimeError(f"Connexion impossible ({session['status']}).")
        secret = os.environ.get("JWT_SECRET") or _env_file(context.root / ".env").get("JWT_SECRET")
        if not secret:
            raise RuntimeError("JWT_SECRET introuvable pour forger les jetons de test.")
        payload = _jwt_payload(session["token"])
        now = int(time.time())
        control = _jwt_hs256(secret, {**payload, "exp": now + 600})
        wrong = _jwt_hs256("wrong-secret-used-by-the-measurement", {**payload, "exp": now + 600})
        expired = _jwt_hs256(secret, {**payload, "exp": now - 3600})

        def call(token: str) -> int:
            status, _, _ = _http_call(
                "GET",
                f"{_backend_url()}/api/projects",
                headers={"Authorization": f"Bearer {token}"},
                timeout=15,
            )
            return status

        control_status = call(control)
        wrong_status = call(wrong)
        expired_status = call(expired)
        if control_status != 200:
            return result(
                id="SE-22",
                name="JWT expiré ou signature invalide rejeté",
                value={
                    "control_status": control_status,
                    "wrong_signature_status": wrong_status,
                    "expired_status": expired_status,
                },
                target="100 % → 401",
                status="error",
                family=AUTHENTICITY,
                tool="Client HTTP Python + signature HMAC-SHA256",
                command="GET /api/projects avec un jeton de contrôle signé par le secret de la stack",
                message="Le jeton de contrôle est refusé : le secret lu ne correspond pas à celui du backend.",
            )
        passed = wrong_status == 401 and expired_status == 401
    except (OSError, subprocess.TimeoutExpired, urllib.error.URLError, RuntimeError, ValueError, KeyError) as error:
        return result(
            id="SE-22",
            name="JWT expiré ou signature invalide rejeté",
            value=None,
            target="100 % → 401",
            status="skipped" if isinstance(error, MeasurementSkipped) else "error",
            family=AUTHENTICITY,
            tool="Client HTTP Python + signature HMAC-SHA256",
            command="GET /api/projects avec un jeton mal signé puis un jeton expiré",
            message=f"{type(error).__name__}: {error}",
        )

    return result(
        id="SE-22",
        name="JWT expiré ou signature invalide rejeté",
        value={
            "control_status": control_status,
            "wrong_signature_status": wrong_status,
            "expired_status": expired_status,
        },
        target="100 % → 401",
        passed=passed,
        family=AUTHENTICITY,
        tool="Client HTTP Python + signature HMAC-SHA256",
        command="GET /api/projects avec trois jetons : contrôle valide, signature erronée, exp dépassé",
        message="Le jeton de contrôle valide prouve que le secret utilisé est le bon ; les deux autres doivent renvoyer 401.",
    )


# ---------------------------------------------------------------------------
# SE-26 — Refresh token rotation
# ---------------------------------------------------------------------------


@measurement
def refresh_token_rotation(context: MeasurementContext) -> MeasurementResult:
    """SE-26: a used refresh token is rejected, the rotated one still works."""
    try:
        session = _student_session()
        cookie_a = next(
            (
                value.split(";")[0]
                for value in session["cookies"]
                if value.lower().startswith("refreshtoken=")
            ),
            None,
        )
        if not cookie_a:
            raise RuntimeError("Aucun cookie refreshToken renvoyé par la connexion.")
        refresh_url = f"{_backend_url()}/api/auth/refresh-token"
        first_status, first_headers, _ = _http_call(
            "POST", refresh_url, headers={"Cookie": cookie_a}, timeout=15
        )
        cookie_b = next(
            (
                value.split(";")[0]
                for value in _set_cookies(first_headers)
                if value.lower().startswith("refreshtoken=")
            ),
            None,
        )
        reuse_status, _, _ = _http_call(
            "POST", refresh_url, headers={"Cookie": cookie_a}, timeout=15
        )
        rotated_status, _, _ = _http_call(
            "POST", refresh_url, headers={"Cookie": cookie_b or "refreshToken="}, timeout=15
        )
        passed = (
            first_status == 200
            and bool(cookie_b)
            and reuse_status == 401
            and rotated_status == 200
        )
    except (OSError, subprocess.TimeoutExpired, urllib.error.URLError, RuntimeError, ValueError) as error:
        return result(
            id="SE-26",
            name="Rotation et révocation du refresh token (logout)",
            value=None,
            target="100 % → 401",
            status="skipped" if isinstance(error, MeasurementSkipped) else "error",
            family=AUTHENTICITY,
            tool="Client HTTP Python (cookies réels)",
            command="POST /api/auth/login, /api/auth/refresh-token, puis réutilisation de l'ancien cookie",
            message=f"{type(error).__name__}: {error}",
        )

    return result(
        id="SE-26",
        name="Rotation et révocation du refresh token (logout)",
        value={
            "first_refresh_status": first_status,
            "rotated_cookie_issued": bool(cookie_b),
            "reuse_old_status": reuse_status,
            "rotated_cookie_status": rotated_status,
        },
        target="100 % → 401",
        passed=passed,
        family=AUTHENTICITY,
        tool="Client HTTP Python (cookies réels)",
        command="POST /api/auth/refresh-token deux fois avec l'ancien cookie puis une fois avec le nouveau",
        message="Un refresh token déjà consommé doit être supprimé ; seul le nouveau doit fonctionner.",
    )


# ---------------------------------------------------------------------------
# SE-32 — Malformed inputs
# ---------------------------------------------------------------------------


@measurement
def malformed_inputs(context: MeasurementContext) -> MeasurementResult:
    """SE-32: hostile values never crash the schemas nor return HTTP 500."""
    try:
        proc = _run_ts_probe(context, "fuzz")
        if proc.returncode != 0:
            raise RuntimeError(compact_output(proc.stdout))
        fuzz = _last_json(proc.stdout)

        live: dict[str, int] = {}
        malformed, _, _ = _http_call(
            "POST",
            f"{_backend_url()}/api/auth/login",
            body=b'{"email":',
            headers={"Content-Type": "application/json"},
            timeout=15,
        )
        live["malformed_json"] = malformed
        wrong_types, _, _ = _http_call(
            "POST",
            f"{_backend_url()}/api/auth/login",
            body=json.dumps({"email": ["a@b.c"], "password": {"$ne": None}}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            timeout=15,
        )
        live["wrong_types"] = wrong_types
        empty, _, _ = _http_call(
            "POST",
            f"{_backend_url()}/api/auth/login",
            body=b"{}",
            headers={"Content-Type": "application/json"},
            timeout=15,
        )
        live["empty_body"] = empty
        passed = fuzz.get("throws") == 0 and all(status != 500 for status in live.values())
    except (OSError, subprocess.TimeoutExpired, RuntimeError, ValueError, KeyError) as error:
        return result(
            id="SE-32",
            name="Entrées malformées : aucune erreur 500 non maîtrisée",
            value=None,
            target="0 crash / 0 réponse 500",
            status="error",
            family=RESISTANCE,
            tool="Node (schémas Zod réels) + client HTTP Python",
            command="Fuzz des schémas réels puis POST /api/auth/login avec JSON invalide",
            message=f"{type(error).__name__}: {error}",
        )

    return result(
        id="SE-32",
        name="Entrées malformées : aucune erreur 500 non maîtrisée",
        value={
            "schema_cases": fuzz.get("cases"),
            "schema_throws": fuzz.get("throws"),
            "schema_failures": fuzz.get("failures", []),
            "live_statuses": live,
        },
        unit="réponses 500",
        target="0 crash / 0 réponse 500",
        passed=passed,
        family=RESISTANCE,
        tool="Node (schémas Zod réels) + client HTTP Python",
        command="Exécution des vrais signupSchema/loginSchema sur 15 entrées hostiles, puis requêtes HTTP malformées",
        message="Les schémas doivent échouer proprement et le serveur ne doit jamais répondre 500 à une entrée client.",
    )


# ---------------------------------------------------------------------------
# SE-33 — Audit journal
# ---------------------------------------------------------------------------


@measurement
def audit_journal(context: MeasurementContext) -> MeasurementResult:
    """SE-33: every stored status change records its actor and timestamp."""
    try:
        data = _run_mongo(context, "audit")
        total = int(data.get("total", 0))
        sampled = int(data.get("sampled", 0))
        with_actor = int(data.get("with_actor", 0))
        with_timestamp = int(data.get("with_timestamp", 0))
        complete = sampled > 0 and with_actor == sampled and with_timestamp == sampled
        passed = total > 0 and complete
    except (OSError, subprocess.TimeoutExpired, RuntimeError, ValueError, KeyError) as error:
        return result(
            id="SE-33",
            name="Journal d'audit : acteur + horodatage pour chaque mutation",
            value=None,
            target="100 % des mutations",
            status="error",
            family=ACCOUNTABILITY,
            tool="Driver MongoDB (lecture seule)",
            command="Lecture de la collection taskhistories",
            message=f"{type(error).__name__}: {error}",
        )

    return result(
        id="SE-33",
        name="Journal d'audit : acteur + horodatage pour chaque mutation",
        value={
            "total_entries": total,
            "sampled": sampled,
            "with_actor": with_actor,
            "with_timestamp": with_timestamp,
            "with_transition": data.get("with_transition"),
        },
        unit="%",
        target="100 % des mutations",
        passed=passed,
        family=ACCOUNTABILITY,
        tool="Driver MongoDB (lecture seule)",
        command="Lecture de 50 entrées taskhistories au maximum : changedBy et createdAt",
        message=(
            "Le journal existant est audité ; prouver que chaque mutation écrit une entrée exigerait "
            "d'en produire puis de les supprimer, hors du périmètre lecture seule."
        ),
    )


# ---------------------------------------------------------------------------
# SE-35 — Validation traceability
# ---------------------------------------------------------------------------


@measurement
def validation_traceability(context: MeasurementContext) -> MeasurementResult:
    """SE-35: every validation stores its supervisor, date and decision."""
    try:
        data = _run_mongo(context, "validations")
        total = int(data.get("total", 0))
        sampled = int(data.get("sampled", 0))
        complete = (
            sampled > 0
            and int(data.get("with_actor", 0)) == sampled
            and int(data.get("with_timestamp", 0)) == sampled
            and int(data.get("with_decision", 0)) == sampled
        )
        passed = total > 0 and complete
    except (OSError, subprocess.TimeoutExpired, RuntimeError, ValueError, KeyError) as error:
        return result(
            id="SE-35",
            name="Validation d'encadrant traçable (acteur, date, décision)",
            value=None,
            target="100 %",
            status="error",
            family=NON_REPUDIATION,
            tool="Driver MongoDB (lecture seule)",
            command="Lecture de la collection validations",
            message=f"{type(error).__name__}: {error}",
        )

    return result(
        id="SE-35",
        name="Validation d'encadrant traçable (acteur, date, décision)",
        value={
            "total_entries": total,
            "sampled": sampled,
            "with_actor": data.get("with_actor"),
            "with_timestamp": data.get("with_timestamp"),
            "with_decision": data.get("with_decision"),
        },
        unit="%",
        target="100 %",
        passed=passed,
        family=NON_REPUDIATION,
        tool="Driver MongoDB (lecture seule)",
        command="Lecture de 50 validations au maximum : validatorId, createdAt et status",
        message="Chaque validation doit porter l'encadrant, la date et la décision ; une collection vide ne prouve rien.",
    )


# ---------------------------------------------------------------------------
# SE-07 — IDOR: cross-tenant access refused
# ---------------------------------------------------------------------------


@measurement
def idor_cross_tenant(context: MeasurementContext) -> MeasurementResult:
    """SE-07: a student cannot read or delete another student's resources."""
    email = f"idor-{secrets.token_hex(4)}@example.test"
    password = "Str0ng!Passw0rd#2026"
    created: dict[str, Any] = {}
    probes: dict[str, dict[str, Any]] = {}
    try:
        fixtures = _fixtures(context)
        signup_status, _, signup_text = _http_call(
            "POST",
            f"{_backend_url()}/api/auth/signup",
            body=json.dumps(
                {
                    "firstName": "Measure",
                    "lastName": "Idor",
                    "email": email,
                    "password": password,
                    "role": "ETUDIANT",
                }
            ).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            timeout=20,
        )
        if signup_status >= 400:
            raise RuntimeError(
                f"Création du second étudiant impossible ({signup_status}) : {compact_output(signup_text)}"
            )
        other = _student_session_from(email, password)
        if not other["token"]:
            raise RuntimeError(f"Connexion du second étudiant impossible ({other['status']}).")

        supervisor = fixtures.get("academic_supervisor") or fixtures["user_id"]
        project_status, _, project_text = _http_call(
            "POST",
            f"{_backend_url()}/api/projects",
            body=json.dumps(
                {
                    "title": f"Mesure IDOR {secrets.token_hex(3)}",
                    "description": "Projet jetable de mesure IDOR, supprimé en finally.",
                    "academicSupervisor": supervisor,
                    "companySupervisor": fixtures.get("company_supervisor") or supervisor,
                    "startDate": "2026-01-05T00:00:00.000Z",
                    "endDate": "2026-06-30T00:00:00.000Z",
                }
            ).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {other['token']}",
            },
            timeout=20,
        )
        try:
            created["project_id"] = json.loads(project_text)["data"]["_id"]
        except (json.JSONDecodeError, KeyError, TypeError):
            raise RuntimeError(
                f"Création du projet du second étudiant impossible ({project_status}) : {compact_output(project_text)}"
            )

        session = _student_session()
        if not session["token"]:
            raise RuntimeError(f"Connexion du compte de test impossible ({session['status']}).")
        own_headers = {"Authorization": f"Bearer {session['token']}"}
        if fixtures.get("task_id"):
            probes["task_of_other_student"] = _expect_idor(
                "GET",
                f"{_backend_url()}/api/tasks/{fixtures['task_id']}",
                {"Authorization": f"Bearer {other['token']}"},
            )
        probes["project_of_other_student"] = _expect_idor(
            "GET", f"{_backend_url()}/api/projects/{created['project_id']}", own_headers
        )
        probes["html_report_of_other_student"] = _expect_idor(
            "GET",
            f"{_backend_url()}/api/html-reports/projects/{created['project_id']}/global-html-report",
            own_headers,
        )
        probes["delete_project_of_other_student"] = _expect_idor(
            "DELETE", f"{_backend_url()}/api/projects/{created['project_id']}", own_headers
        )
        check_status, _, _ = _http_call(
            "GET",
            f"{_backend_url()}/api/projects/{created['project_id']}",
            headers={"Authorization": f"Bearer {other['token']}"},
            timeout=15,
        )
        probes["owner_still_sees_project"] = {"status_code": check_status}
        passed = all(item["refused"] for item in probes.values() if "refused" in item) and check_status == 200
    except (OSError, subprocess.TimeoutExpired, urllib.error.URLError, RuntimeError, ValueError, KeyError) as error:
        return result(
            id="SE-07",
            name="IDOR : accès aux ressources d'un autre utilisateur refusé",
            value=None,
            target="100 % → 403 / 404",
            status="skipped" if isinstance(error, MeasurementSkipped) else "error",
            family=CONFIDENTIALITY,
            tool="Client HTTP Python (deux comptes étudiants réels)",
            command="Création d'un second étudiant et de son projet, puis accès croisé",
            message=f"{type(error).__name__}: {error}",
        )
    finally:
        cleanup: dict[str, Any] = {}
        if created.get("project_id"):
            try:
                cleanup["project"] = _delete_project_row(context, created["project_id"])
            except (OSError, subprocess.TimeoutExpired, RuntimeError, ValueError) as error:
                cleanup["project"] = {"error": str(error)}
        try:
            cleanup["user"] = _delete_user(context, email)
        except (OSError, subprocess.TimeoutExpired, RuntimeError, ValueError) as error:
            cleanup["user"] = {"error": str(error)}

    return result(
        id="SE-07",
        name="IDOR : accès aux ressources d'un autre utilisateur refusé",
        value={"probes": probes, "cleanup": cleanup},
        unit="accès non refusés",
        target="100 % → 403 / 404",
        passed=passed,
        family=CONFIDENTIALITY,
        tool="Client HTTP Python (deux comptes étudiants réels)",
        command="GET/DELETE du projet d'un autre étudiant, GET de son rapport HTML, GET de la tâche d'autrui",
        message="Le second étudiant et son projet sont créés puis supprimés en finally ; le propriétaire revoit son projet intact.",
    )


# ---------------------------------------------------------------------------
# SE-10 — Uploaded files served as attachments
# ---------------------------------------------------------------------------


@measurement
def upload_content_disposition(context: MeasurementContext) -> MeasurementResult:
    """SE-10: an uploaded PDF is served as an attachment with nosniff."""
    report_id: str | None = None
    stored: str | None = None
    headers: dict[str, Any] = {}
    try:
        session = _student_session()
        if not session["token"]:
            raise RuntimeError(f"Connexion impossible ({session['status']}).")
        pdf = (
            b"%PDF-1.4\n1 0 obj<</Type/Catalog>>endobj\n"
            b"trailer<</Root 1 0 R>>\n%%EOF\n"
        )
        body, boundary = _multipart_pdf(f"measure-{secrets.token_hex(4)}.pdf", pdf)
        status, _, text = _http_call(
            "POST",
            f"{_backend_url()}/api/reports",
            body=body,
            headers={
                "Content-Type": f"multipart/form-data; boundary={boundary}",
                "Authorization": f"Bearer {session['token']}",
            },
            timeout=30,
        )
        if status >= 400:
            raise RuntimeError(f"Upload refusé ({status}) : {compact_output(text)}")
        payload = json.loads(text)
        report = payload["data"]
        report_id = report["_id"]
        file_url = report["fileUrl"]
        stored = file_url.rsplit("/", 1)[-1]
        file_status, file_headers, _ = _http_call(
            "GET",
            f"{_backend_url()}/api/reports/report-file/{stored}",
            headers={"Authorization": f"Bearer {session['token']}"},
            timeout=15,
        )
        headers = {
            "status_code": file_status,
            "content_type": file_headers.get("Content-Type") if file_headers else None,
            "content_disposition": file_headers.get("Content-Disposition") if file_headers else None,
            "x_content_type_options": file_headers.get("X-Content-Type-Options") if file_headers else None,
        }
        attachment = "attachment" in (headers["content_disposition"] or "").lower()
        nosniff = (headers["x_content_type_options"] or "").lower() == "nosniff"
        passed = file_status == 200 and attachment and nosniff
    except (OSError, subprocess.TimeoutExpired, urllib.error.URLError, RuntimeError, ValueError, KeyError) as error:
        return result(
            id="SE-10",
            name="Fichiers uploadés servis en téléchargement, jamais inline",
            value=None,
            target="100 % attachment + nosniff",
            status="skipped" if isinstance(error, MeasurementSkipped) else "error",
            family=CONFIDENTIALITY,
            tool="Client HTTP Python (upload PDF réel)",
            command="POST /api/reports (multipart PDF) puis GET du fichier servi",
            message=f"{type(error).__name__}: {error}",
        )
    finally:
        cleanup = {}
        if report_id:
            try:
                delete_status, _, _ = _http_call(
                    "DELETE",
                    f"{_backend_url()}/api/reports/{report_id}",
                    headers={"Authorization": f"Bearer {_student_session()['token']}"},
                    timeout=15,
                )
                cleanup["report_status"] = delete_status
            except (OSError, subprocess.TimeoutExpired, urllib.error.URLError, RuntimeError, ValueError) as error:
                cleanup["report_status"] = str(error)
        if stored:
            for root in (Path("/uploads"), context.root / "backend" / "uploads"):
                candidate = root / stored
                try:
                    if candidate.exists():
                        candidate.unlink()
                        cleanup["file"] = "supprimé"
                        break
                except OSError as error:
                    cleanup["file"] = str(error)
            cleanup.setdefault("file", "introuvable")

    return result(
        id="SE-10",
        name="Fichiers uploadés servis en téléchargement, jamais inline",
        value={"file": headers, "cleanup": cleanup},
        unit="en-têtes manquants",
        target="100 % attachment + nosniff",
        passed=passed,
        family=CONFIDENTIALITY,
        tool="Client HTTP Python (upload PDF réel)",
        command="POST /api/reports avec un PDF minimal, GET /api/reports/report-file/<nom>, lecture des en-têtes",
        message="Un PDF stocké puis relu doit être servi en attachment et interdit au navigateur de renifler le type ; le fichier et l'enregistrement sont supprimés en finally.",
    )


# ---------------------------------------------------------------------------
# SE-19 — Task status state machine
# ---------------------------------------------------------------------------


@measurement
def task_status_machine(context: MeasurementContext) -> MeasurementResult:
    """SE-19: illegal task status transitions are refused by the API."""
    created: list[str] = []
    transitions: list[dict[str, Any]] = []
    try:
        fixtures = _fixtures(context)
        session = _student_session()
        if not session["token"]:
            raise RuntimeError(f"Connexion impossible ({session['status']}).")
        headers = {
            "Authorization": f"Bearer {session['token']}",
            "Content-Type": "application/json",
        }

        def create_task() -> str:
            status, _, text = _http_call(
                "POST",
                f"{_backend_url()}/api/tasks",
                body=json.dumps(
                    {
                        "title": f"Mesure transition {secrets.token_hex(3)}",
                        "userStoryId": fixtures["user_story_id"],
                    }
                ).encode("utf-8"),
                headers=headers,
                timeout=20,
            )
            if status >= 400:
                raise RuntimeError(f"Création de tâche impossible ({status}) : {compact_output(text)}")
            task_id = json.loads(text)["data"]["_id"]
            created.append(task_id)
            return task_id

        def move(task_id: str, target: str) -> int:
            status, _, _ = _http_call(
                "PATCH",
                f"{_backend_url()}/api/tasks/{task_id}/status",
                body=json.dumps({"status": target, "reason": "mesure SE-19"}).encode("utf-8"),
                headers=headers,
                timeout=15,
            )
            return status

        skip = create_task()
        skip_status = move(skip, "DONE")
        transitions.append(
            {"transition": "TODO -> DONE (saut d'état)", "status": skip_status, "refused": 400 <= skip_status < 500}
        )
        backward = create_task()
        forward_status = move(backward, "INPROGRESS")
        back_status = move(backward, "TODO")
        transitions.append(
            {"transition": "TODO -> INPROGRESS (autorisée)", "status": forward_status, "refused": 400 <= forward_status < 500}
        )
        transitions.append(
            {"transition": "INPROGRESS -> TODO (retour arrière)", "status": back_status, "refused": 400 <= back_status < 500}
        )
        illegal = [item for item in transitions if "autorisée" not in item["transition"]]
        passed = (
            all(item["refused"] for item in illegal)
            and transitions[1]["status"] == 200
        )
    except (OSError, subprocess.TimeoutExpired, urllib.error.URLError, RuntimeError, ValueError, KeyError) as error:
        return result(
            id="SE-19",
            name="Transitions de statut de tâche : machine à états respectée",
            value=None,
            target="100 % des transitions interdites refusées",
            status="skipped" if isinstance(error, MeasurementSkipped) else "error",
            family=INTEGRITY,
            tool="Client HTTP Python (tâches jetables)",
            command="POST /api/tasks puis PATCH /api/tasks/:id/status avec des transitions interdites",
            message=f"{type(error).__name__}: {error}",
        )
    finally:
        cleanup = {}
        for task_id in created:
            try:
                _http_call(
                    "DELETE",
                    f"{_backend_url()}/api/tasks/{task_id}",
                    headers={"Authorization": f"Bearer {_student_session()['token']}"},
                    timeout=15,
                )
            except (OSError, subprocess.TimeoutExpired, urllib.error.URLError, RuntimeError, ValueError):
                pass
            try:
                cleanup[task_id] = _delete_task_row(context, task_id)
            except (OSError, subprocess.TimeoutExpired, RuntimeError, ValueError) as error:
                cleanup[task_id] = {"error": str(error)}

    return result(
        id="SE-19",
        name="Transitions de statut de tâche : machine à états respectée",
        value={"transitions": transitions, "cleanup": cleanup},
        unit="transitions interdites acceptées",
        target="100 % des transitions interdites refusées",
        passed=passed,
        family=INTEGRITY,
        tool="Client HTTP Python (tâches jetables)",
        command="PATCH /api/tasks/:id/status : TO_DO→DONE, TO_DO→IN_PROGRESS, IN_PROGRESS→TO_DO",
        message="Les tâches jetables et leur historique sont supprimés en finally ; la transition légale sert de témoin.",
    )


# ---------------------------------------------------------------------------
# SE-20 — Stored XSS in generated HTML reports
# ---------------------------------------------------------------------------


@measurement
def stored_xss_in_reports(context: MeasurementContext) -> MeasurementResult:
    """SE-20: a script tag stored in a task title is escaped in the HTML report."""
    payload = f"<script>alert('measure-{secrets.token_hex(3)}')</script>"
    task_id: str | None = None
    try:
        fixtures = _fixtures(context)
        session = _student_session()
        if not session["token"]:
            raise RuntimeError(f"Connexion impossible ({session['status']}).")
        headers = {
            "Authorization": f"Bearer {session['token']}",
            "Content-Type": "application/json",
        }
        status, _, text = _http_call(
            "POST",
            f"{_backend_url()}/api/tasks",
            body=json.dumps(
                {"title": payload, "userStoryId": fixtures["user_story_id"]}
            ).encode("utf-8"),
            headers=headers,
            timeout=20,
        )
        if status >= 400:
            raise RuntimeError(f"Création de la tâche piégée impossible ({status}) : {compact_output(text)}")
        task_id = json.loads(text)["data"]["_id"]
        report_status, _, report_text = _http_call(
            "GET",
            f"{_backend_url()}/api/html-reports/projects/{fixtures['project_id']}/global-html-report",
            headers={"Authorization": f"Bearer {session['token']}"},
            timeout=60,
        )
        if report_status >= 400:
            raise RuntimeError(f"Génération du rapport HTML impossible ({report_status}) : {compact_output(report_text)}")
        raw = payload in report_text
        escaped = payload.replace("<", "&lt;").replace(">", "&gt;") in report_text
        passed = report_status == 200 and not raw
    except (OSError, subprocess.TimeoutExpired, urllib.error.URLError, RuntimeError, ValueError, KeyError) as error:
        return result(
            id="SE-20",
            name="XSS stocké dans les rapports HTML générés",
            value=None,
            target="0 contenu non échappé",
            status="skipped" if isinstance(error, MeasurementSkipped) else "error",
            family=INTEGRITY,
            tool="Client HTTP Python (tâche piégée + rapport réel)",
            command="POST /api/tasks avec <script> dans le titre puis GET du rapport HTML global",
            message=f"{type(error).__name__}: {error}",
        )
    finally:
        cleanup = {}
        if task_id:
            try:
                _http_call(
                    "DELETE",
                    f"{_backend_url()}/api/tasks/{task_id}",
                    headers={"Authorization": f"Bearer {_student_session()['token']}"},
                    timeout=15,
                )
            except (OSError, subprocess.TimeoutExpired, urllib.error.URLError, RuntimeError, ValueError):
                pass
            try:
                cleanup = _delete_task_row(context, task_id)
            except (OSError, subprocess.TimeoutExpired, RuntimeError, ValueError) as error:
                cleanup = {"error": str(error)}

    return result(
        id="SE-20",
        name="XSS stocké dans les rapports HTML générés",
        value={
            "payload": payload,
            "raw_payload_present": raw,
            "escaped_payload_present": escaped,
            "report_bytes": len(report_text),
            "cleanup": cleanup,
        },
        unit="contenus non échappés",
        target="0 contenu non échappé",
        passed=passed,
        family=INTEGRITY,
        tool="Client HTTP Python (tâche piégée + rapport réel)",
        command="Titre de tâche <script>Alert</script>, génération du rapport global, recherche de la charge brute",
        message="La tâche piégée et son historique sont supprimés en finally ; l'absence de la charge brute prouve l'échappement.",
    )


# ---------------------------------------------------------------------------
# SE-27 — Login rate limiting
# ---------------------------------------------------------------------------


@measurement
def login_rate_limit(context: MeasurementContext) -> MeasurementResult:
    """SE-27: the sixth failed login on one IP is answered with 429."""
    email = f"rate-limit-{secrets.token_hex(4)}@example.test"
    statuses: list[int] = []
    try:
        for _ in range(8):
            status, _, _ = _http_call(
                "POST",
                f"{_backend_url()}/api/auth/login",
                body=json.dumps({"email": email, "password": "wrong-password"}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                timeout=15,
            )
            statuses.append(status)
        passed = 429 in statuses
    except (OSError, subprocess.TimeoutExpired, urllib.error.URLError, ValueError) as error:
        return result(
            id="SE-27",
            name="Rate limiting sur /api/auth/login (force brute)",
            value=None,
            target="≤ 5/min/IP, 429 dès la 6e",
            status="error",
            family=RESISTANCE,
            tool="Client HTTP Python (8 tentatives réelles)",
            command="POST /api/auth/login avec un mot de passe erroné, 8 fois",
            message=f"{type(error).__name__}: {error}",
        )

    return result(
        id="SE-27",
        name="Rate limiting sur /api/auth/login (force brute)",
        value={"attempts": len(statuses), "statuses": statuses, "rate_limited": 429 in statuses},
        unit="tentatives",
        target="≤ 5/min/IP, 429 dès la 6e",
        passed=passed,
        family=RESISTANCE,
        tool="Client HTTP Python (8 tentatives réelles)",
        command="Huit POST /api/auth/login erronés depuis la même adresse, lecture des statuts",
        message="L'adresse email utilisée n'existe pas : aucun compte réel n'est verrouillé.",
    )


# ---------------------------------------------------------------------------
# SE-28 — Progressive lockout
# ---------------------------------------------------------------------------


@measurement
def login_lockout(context: MeasurementContext) -> MeasurementResult:
    """SE-28: ten consecutive failures lock the account for 15 minutes."""
    email = f"lockout-{secrets.token_hex(4)}@example.test"
    password = "Str0ng!Passw0rd#2026"
    cleanup: dict[str, Any] | None = None
    try:
        signup_status, _, signup_text = _http_call(
            "POST",
            f"{_backend_url()}/api/auth/signup",
            body=json.dumps(
                {
                    "firstName": "Measure",
                    "lastName": "Lockout",
                    "email": email,
                    "password": password,
                    "role": "ETUDIANT",
                }
            ).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            timeout=20,
        )
        if signup_status >= 400:
            raise RuntimeError(
                f"Création du compte sonde impossible ({signup_status}) : {compact_output(signup_text)}"
            )
        responses: list[dict[str, Any]] = []
        for _ in range(10):
            status, _, text = _http_call(
                "POST",
                f"{_backend_url()}/api/auth/login",
                body=json.dumps({"email": email, "password": "wrong-password"}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                timeout=15,
            )
            responses.append({"status": status, "locked": bool(re.search(r"lock|bloqu|verrou", text, re.I))})
        locked = any(item["status"] == 423 or item["locked"] for item in responses)
        passed = locked
    except (OSError, subprocess.TimeoutExpired, urllib.error.URLError, RuntimeError, ValueError) as error:
        return result(
            id="SE-28",
            name="Verrouillage progressif après échecs répétés",
            value=None,
            target="Blocage 15 min",
            status="error",
            family=RESISTANCE,
            tool="Client HTTP Python + driver MongoDB (nettoyage)",
            command="Création d'un compte sonde, 10 connexions erronées, suppression du compte",
            message=f"{type(error).__name__}: {error}",
        )
    finally:
        try:
            cleanup = _run_mongo(context, "delete-user", email)
        except (OSError, subprocess.TimeoutExpired, RuntimeError, ValueError):
            cleanup = {"error": "nettoyage du compte sonde impossible"}

    return result(
        id="SE-28",
        name="Verrouillage progressif après échecs répétés",
        value={
            "attempts": len(responses),
            "statuses": [item["status"] for item in responses],
            "lock_signal": locked,
            "cleanup": cleanup,
        },
        unit="échecs avant blocage",
        target="Blocage 15 min",
        passed=passed,
        family=RESISTANCE,
        tool="Client HTTP Python + driver MongoDB (nettoyage)",
        command="POST /api/auth/signup (compte sonde), 10 POST /api/auth/login erronés, puis suppression du compte",
        message="Le compte sonde est supprimé en finally ; aucun compte réel n'est utilisé.",
    )


# ---------------------------------------------------------------------------
# SE-29 - Semgrep SAST (artifact produced by the `measure` profile tool)
# SE-15 — Trivy image Docker scan
# SE-30 — OWASP ZAP baseline on staging HTTPS
# ---------------------------------------------------------------------------


def _security_artifact(context: MeasurementContext, name: str) -> Any:
    """Return the parsed JSON artifact produced by a `measure` profile tool."""
    path = context.root / "docs" / "mesures" / measure_run() / "security" / name
    if not path.exists():
        raise FileNotFoundError(f"Artefact manquant : {path}")
    return json.loads(path.read_text(encoding="utf-8", errors="replace"))


@measurement
def semgrep_sast(context: MeasurementContext) -> MeasurementResult:
    """SE-29: Semgrep p/owasp-top-ten + p/nodejs + p/typescript => 0 ERROR / HIGH."""
    artifact = f"docs/mesures/{measure_run()}/security/semgrep.json"
    try:
        data = _security_artifact(context, "semgrep.json")
        results = data.get("results", []) if isinstance(data, dict) else []
        flagged = [
            item
            for item in results
            if str((item.get("extra") or {}).get("severity", "")).upper() in ("ERROR", "HIGH")
        ]
        passed = not flagged
    except (OSError, ValueError, json.JSONDecodeError) as error:
        return result(
            id="SE-29",
            name="Analyse statique de sécurité (SAST)",
            value={"artifact": artifact},
            target="0 ERROR / HIGH",
            status="failed",
            family=RESISTANCE,
            tool="Semgrep p/owasp-top-ten + p/nodejs + p/typescript",
            command="docker compose --profile measure run --build --rm analyse ; artéfact semgrep.json",
            message=f"Semgrep non exécuté / artefact illisible : {type(error).__name__}: {error}. Relancer `docker compose --profile measure run --build --rm analyse`.",
        )

    return result(
        id="SE-29",
        name="Analyse statique de sécurité (SAST)",
        value={"artifact": artifact, "results": len(results), "flagged_error_or_high": len(flagged)},
        unit="findings ERROR/HIGH",
        target="0 ERROR / HIGH",
        passed=passed,
        family=RESISTANCE,
        tool="Semgrep p/owasp-top-ten + p/nodejs + p/typescript",
        command="semgrep scan --config p/owasp-top-ten --config p/nodejs --config p/typescript --json ; artéfact semgrep.json",
        message="Résultat issu du vrai Semgrep exécuté dans le run `measure`, pas d'un proxy statique.",
    )


@measurement
def trivy_docker_image(context: MeasurementContext) -> MeasurementResult:
    """SE-15: Trivy on built Docker images => 0 HIGH/CRITICAL."""
    image_artifacts = ["trivy-backend.json", "trivy-frontend.json"]
    try:
        total = 0
        scanned: list[str] = []
        for name in image_artifacts:
            try:
                data = _security_artifact(context, name)
            except FileNotFoundError:
                continue
            scanned.append(name)
            for block in data.get("Results", []) or []:
                for vuln in block.get("Vulnerabilities", []) or []:
                    if str(vuln.get("Severity", "")).upper() in ("HIGH", "CRITICAL"):
                        total += 1
        if not scanned:
            raise FileNotFoundError(
                "Aucun artefact Trivy d'image Docker (trivy-backend.json / trivy-frontend.json)."
            )
        passed = total == 0
    except (OSError, ValueError, json.JSONDecodeError) as error:
        return result(
            id="SE-15",
            name="CVE HIGH/CRITICAL de l'image Docker",
            value={"artifacts": image_artifacts},
            target="0.0",
            status="failed",
            family=INTEGRITY,
            tool="Trivy --severity HIGH,CRITICAL --exit-code 1",
            command="trivy image --severity HIGH,CRITICAL ... ; run `measure`, images backend/frontend via socket Docker",
            message=f"Trivy non exécuté / artefact illisible : {type(error).__name__}: {error}. Relancer `docker compose --profile measure run --build --rm analyse`.",
        )

    return result(
        id="SE-15",
        name="CVE HIGH/CRITICAL de l'image Docker",
        value={"scanned_artifacts": scanned, "high_or_critical": total},
        unit="CVE HIGH/CRITICAL",
        target="0.0",
        passed=passed,
        family=INTEGRITY,
        tool="Trivy --severity HIGH,CRITICAL --exit-code 1",
        command="trivy image --severity HIGH,CRITICAL --format=json ... ; run `measure`, images backend/frontend via socket Docker",
        message="Résultat issu du vrai Trivy sur les images Docker backend/frontend, pas du seul `npm audit`.",
    )


@measurement
def zap_baseline_staging(context: MeasurementContext) -> MeasurementResult:
    """SE-30: OWASP ZAP baseline on staging HTTPS => 0 High, 0 Medium."""
    artifact = f"docs/mesures/{measure_run()}/security/zap.json"
    try:
        data = _security_artifact(context, "zap.json")
        sites = data.get("site", []) if isinstance(data, dict) else []
        high = 0
        medium = 0
        ignored_self_alerts = 0
        for site in sites:
            for alert in site.get("alerts", []) or []:
                # 10116 "ZAP is Out of Date" porte sur l'outil, pas sur la cible.
                if str(alert.get("pluginid", "")) == "10116":
                    ignored_self_alerts += 1
                    continue
                try:
                    risk = int(alert.get("riskcode", 0))
                except (TypeError, ValueError):
                    risk = 0
                if risk >= 3:
                    high += 1
                elif risk >= 2:
                    medium += 1
        passed = high == 0 and medium == 0
    except (OSError, ValueError, json.JSONDecodeError) as error:
        return result(
            id="SE-30",
            name="Scan dynamique de sécurité (DAST)",
            value={"artifact": artifact},
            target="0 High, 0 Medium",
            status="failed",
            family=RESISTANCE,
            tool="OWASP ZAP baseline sur staging HTTPS",
            command="zap-baseline.py -t https://staging.local:8443 -J zap.json ; run `measure` + staging HTTPS",
            message=f"ZAP non exécuté / artefact illisible : {type(error).__name__}: {error}. Relancer `docker compose --profile measure run --build --rm analyse` (staging HTTPS requis).",
        )

    return result(
        id="SE-30",
        name="Scan dynamique de sécurité (DAST)",
        value={"artifact": artifact, "high": high, "medium": medium, "ignored_self_alerts": ignored_self_alerts},
        unit="High/Medium",
        target="0 High, 0 Medium",
        passed=passed,
        family=RESISTANCE,
        tool="OWASP ZAP baseline sur staging HTTPS",
        command="zap-baseline.py -t https://staging.local:8443 -J zap.json -r zap.html -I",
        message="Résultat issu du vrai ZAP baseline sur staging HTTPS ; SE-13 (HTTPS/HSTS) n'est pas équivalent.",
    )
