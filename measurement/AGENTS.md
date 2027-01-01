# AGENTS.md — measurement runner

Guide for agents adding or changing quality measurements. The goal: a new measurement must not change the behaviour, IDs, or output of the existing ones.

## How it fits together

```
python3 -m measurement
  └─ runner.main()
       ├─ imports measurement.checks   ← registration happens here
       ├─ iterates core.REGISTRY       ← checks run in registration order
       ├─ catches per-check exceptions
       └─ writes the JSON report       ← report.schema.json
```

| File | Role | Change policy |
| --- | --- | --- |
| `core.py` | `MeasurementContext`, `MeasurementResult`, `@measurement`, `result()` | Contract. Additive changes only. |
| `checks.py` | Built-in checks; each is one `@measurement` function | Add new functions here. |
| `runner.py` | Report envelope, git metadata, error isolation, exit code | Touch only to import a new check module. |
| `gate.py` | Blocking CI quality gate: security policy plus no-regression comparison against the best previous report | Keep the CLI usable with a single report path; add `METRIC_SPECS` entries for new measurement IDs. |
| `test_gate.py` | Stdlib unit tests for the gate (green/red, skipped prerequisites, noise tolerances, best-of-history) | Add a case when the gate policy changes. |
| `../docs/mesures/best/measurements.json` | Committed CI baseline the workflow compares against | Refresh from a green CI run when the accepted baseline legitimately changes; never hand-edit metrics. |
| `report.schema.json` | Output contract | Update only when a field is genuinely new; never change `schema_version` casually. |
| `browser_measurement.mjs` | Playwright/axe helper used by `WEB-01` | Keep its stdout a single JSON object. |
| `Dockerfile`, `package.json`, `package-lock.json` | Pinned analyzer image and JS deps | Any dependency change must be exact-pinned and rebuilt. |
| `../../docs/mesures/v0/measurements.json` | Generated baseline report | Never edit by hand. |

## Hard rules

1. **Never rename, remove, or repurpose an existing ID** (`STACK-01`, `SE-14`, `SE-01`, `WEB-01`). Baseline comparisons depend on them. Their `target` strings are part of that contract too.
2. **IDs must be unique.** Before using an ID, confirm it is unused:
   ```sh
   grep -rn 'id="XX-01"' measurement/
   ```
   No output means the ID is free. (A check may repeat its own ID across success/failure branches — that is fine.)
3. **No work at import time.** No network calls, subprocesses, file writes, or environment reads at module level. The only allowed import-time side effect is the `@measurement` decorator appending to `REGISTRY`.
4. **Do not mutate shared state.** No module-level mutable caches and no writes to `REGISTRY` from a check. All checks share one `MeasurementContext` per run, so treat it as read-only.
5. **Expected failure is a result, not an exception.** Return `status="failed"`, `"skipped"`, or `"error"` instead of raising. The runner catches unexpected exceptions, but the fallback entry loses your ID, family, target, and metadata.
6. **`value` must be JSON-serializable**: `str`, `int`, `float`, `bool`, `None`, `list`, `dict`. Convert `Path`, `datetime`, `set`, and exceptions first.
7. **Always bound work with a timeout** on subprocesses and HTTP calls.
8. **Use the right paths.** `context.root` is the repository being measured (e.g. `/workspace`). `context.workspace` is a temp directory deleted after the run. Never write into the repo; scratch output goes in `workspace` under a filename unique to your check.
9. **Read service URLs from env with Compose defaults**, so the check works both in and out of Docker:
   ```python
   os.environ.get("MEASUREMENT_FRONTEND_URL", "http://frontend")
   os.environ.get("MEASUREMENT_BACKEND_URL", "http://backend:3000")
   ```
10. **No new Python dependencies.** The analyzer image installs only the standard library. New JS dependencies must be exact-pinned in `package.json` + `package-lock.json` and installed in `Dockerfile` with `npm ci`.
11. **Measurements must be read-only and repeatable.** Do not create users, seed data, or mutate the stack. If a measurement genuinely needs setup, do it and undo it in `finally`, and document it.
12. **Do not reorder existing checks** or drop the `from . import checks` import in `runner.py` — that import is what registers them.

## Status semantics

| Status | Use when |
| --- | --- |
| `passed` | The check ran and met its target. |
| `failed` | The check ran and did not meet its target. |
| `skipped` | A prerequisite is unavailable (tool missing, feature not applicable). |
| `error` | The measurement itself is broken (parse failure, crash, timeout). |

The runner exits `1` when any measurement is `error`, and `0` otherwise. `failed` is a valid quality outcome, not a runner failure.

## Add a measurement

1. Pick a unique ID and a `family` (for example `Security (ISO/IEC 25010 integrity)`).
2. Add one function to `checks.py`:

   ```python
   @measurement
   def my_metric(context: MeasurementContext) -> MeasurementResult:
       """One sentence describing what is measured and against what target."""
       try:
           value = do_the_work(context)
       except (OSError, subprocess.TimeoutExpired) as error:
           return result(
               id="XX-01",
               name="Human-readable measurement name",
               value=None,
               target="What a pass looks like",
               status="error",
               family="Family / category",
               tool="Tool name",
               command="Exact command or request used",
               message=f"{type(error).__name__}: {error}",
           )
       return result(
           id="XX-01",
           name="Human-readable measurement name",
           value=value,
           unit="optional unit",
           target="What a pass looks like",
           passed=meets_target(value),
           family="Family / category",
           tool="Tool name",
           command="Exact command or request used",
           message="Caveats that affect interpretation.",
       )
   ```

3. If the check is large or pulls in its own tooling, put it in a new module (`measurement/my_check.py`) and register it in `runner.py`:
   ```python
   from . import checks as _checks  # noqa: F401 - imports register built-in checks
   from . import my_check as _my_check  # noqa: F401 - registers additional checks
   ```
4. Confirm the ID is unique (see rule 2).
5. Run and verify (below).
6. Add the new ID to the list in this file.

## Report contract

Each entry in `measurements` has:

| Field | Required | Notes |
| --- | --- | --- |
| `id` | yes | Stable, unique, uppercase prefix + number. |
| `name` | yes | Short human-readable label. |
| `status` | yes | `passed`, `failed`, `skipped`, or `error`. |
| `value` | no | Any JSON value; the evidence. |
| `unit` | no | Unit of `value`. |
| `target` | no | Threshold or expected state. |
| `message` | no | Caveats, redaction notes, or failure detail. |
| `family` | no | Quality family / ISO 25010 category. |
| `tool` | no | Tool that produced the evidence. |
| `command` | no | Reproducible command or request. |

`progress` is derived from `REGISTRY`, so it updates automatically. Do not hardcode counts.

## Run and verify

Full stack, from the repository root:

```sh
docker compose --profile measure run --build --rm analyse
```

This starts MongoDB, backend, and frontend, waits for health checks, runs the analyzer, and writes `docs/mesures/v0/measurements.json`. The stack stays up afterwards; stop it with `docker compose down` (add `-v` to drop MongoDB data).

> The Compose command overwrites the committed `v0` baseline. To measure the current code without touching it, set `MEASURE_RUN`: every tool (runner, Semgrep, Trivy, ZAP, SonarQube) then writes to `docs/mesures/<MEASURE_RUN>/` and the checks read their artefacts from there. Without the variable the run is the `v0` baseline, unchanged.
>
> ```sh
> MEASURE_RUN=dev docker compose --profile measure run --build --rm analyse
> ```
>
> PowerShell: `$env:MEASURE_RUN = "dev"; docker compose --profile measure run --build --rm analyse; Remove-Item Env:MEASURE_RUN`
>
> `measure_run()` in `core.py` reads the variable at measurement time (never at import) and only accepts `[A-Za-z0-9._-]+`, falling back to `v0`, so no value can escape `docs/mesures/`.

Quick local run (tools must be installed; service-dependent checks will report `error`, which is expected without the stack):

```sh
python3 -m measurement --root . --output /tmp/measurements.json
```

Checklist before declaring done:

- [ ] The run completes and every existing ID appears exactly once.
- [ ] Your new ID appears exactly once with the expected status.
- [ ] `progress.total` increased by exactly one.
- [ ] No new `error` entries come from your change.
- [ ] The report still validates against `report.schema.json`.
- [ ] You did not modify `docs/mesures/v0/measurements.json` by hand.

## Current measurements

- `CODE-01` - TypeScript source size snapshot; `CODE-02` - partial SonarQube-to-ISO/IEC 5055 CWE mapping and active TypeScript rule coverage.
- `STACK-01` — live frontend, backend login validation, and the same invalid login through the frontend proxy. MongoDB readiness is enforced by Compose health checks.
- `SE-14` — high/critical dependency advisories from `npm audit` over both committed lockfiles.
- `SE-01` — secrets in Git history reachable from all refs, via Gitleaks.
- `WEB-01` - Playwright login journey, axe-core WCAG 2.0/2.1/2.2 A/AA, 320px horizontal overflow, and LCP.
- `OP-1`, `EP-2`, `IN-1`, `IN-2`, `IN-4`, `AC-3` - interaction capabilities: LCP on authenticated screens, form field labels, colour contrast, Lighthouse score, 320px overflow on the task screen, and keyboard-only completion (`interaction_checks.py`).
- `AR-1`, `OP-2`, `EP-1`, `UE-1`, `IN-3`, `UA-1`, `SD-1` - usability capabilities: specification vocabulary, status-change cost, role permissions, write confirmations, status shown as text, help for non-obvious terms, and task-card self-description (`usability_checks.py`).
- `SE-02`, `SE-04`, `SE-09`, `SE-12`, `SE-16`, `SE-17`, `SE-23`, `SE-24`, `SE-25`, `SE-31`, `SE-34` - security rows measured on the running stack or on the real modules (`security_checks.py`): Gitleaks over the image inputs (`SE-02`), a Playwright login that reads browser storage (`SE-04`), live production error responses (`SE-09`), a 1 MB body (`SE-12`), lockfile tracking plus `npm ci` (`SE-16`), the write-route inventory (`SE-17`), the real `signupSchema` executed by Node (`SE-23`, `SE-25`), the real `config/env.ts` started with a short secret (`SE-24`), and a raw TCP slowloris probe (`SE-31`). `SE-34` remains a source-level journal audit because the analyzer container cannot read the backend's stdout.
- `SE-03`, `SE-05`, `SE-08`, `SE-11`, `SE-13`, `SE-18`, `SE-22`, `SE-26`, `SE-27`, `SE-28`, `SE-32`, `SE-33`, `SE-35`, `SE-07`, `SE-10`, `SE-19`, `SE-20` - security rows measured with live requests, real modules and stored state (`security_checks.py` and its Node helpers): JSON key scan for `password` / `refreshToken` (`SE-03`), real `Set-Cookie` flags (`SE-05`), cross-tenant access (`SE-07`), MongoDB operator payloads (`SE-11`), redirect and HSTS headers (`SE-13`), bcrypt cost read from MongoDB (`SE-18`), forged HS256 tokens (`SE-22`), refresh rotation and reuse (`SE-26`), eight failed logins for rate limiting (`SE-27`), ten failures on a throwaway account for lockout (`SE-28`), Zod fuzzing plus HTTP 500 probes (`SE-32`), audit collections (`SE-33`), validation traceability (`SE-35`), cross-tenant write/read/delete probes with throwaway accounts (`SE-07`), upload inspection (`SE-10`), task status transitions (`SE-19`) and XSS in generated HTML (`SE-20`).
- `CODE-02` - SonarQube open issues whose rules reference an ISO/IEC 5055 CWE, by characteristic; active TypeScript rule coverage is reported alongside the issue count.

## Known limits

- `WEB-01` covers only the public login form. Protected workflows need a seeded test account and are not covered.
- LCP is a lab measurement of `/login` in the pinned Chromium container.
- `npm audit` results move when registry advisories change.
- The frontend image packages the app with Vite and skips the strict TypeScript build because the current baseline has TypeScript errors.
- `run.application_worktree_clean` covers only `backend/` and `frontend/`; measurement tooling and output are expected to live outside the frozen application snapshot. The status probe runs with `-c core.autocrlf=true` because the workspace is mounted from a Windows checkout (CRLF files, LF index); without it every file would look modified inside the container.
- `OP-2`, `AR-1`, `EP-1`, `IN-3`, `UA-1`, `SD-1` and `UE-1` read whatever project/sprint/story/task exists in the database: they report `skipped` when the data is missing. The reference run uses a small demonstration dataset stored in the local MongoDB volume (project « Projet de démonstration PFE », two supervisor test accounts); it is not reproducible from Git alone.
- `SE-02` scans the directories copied by the Dockerfiles (`backend/`, `frontend/`) with Gitleaks, minus what `.dockerignore` excludes. It does not scan `node_modules`, which the image installs from the lockfile, nor the final image layers (that is `SE-15`).
- `SE-34` is a source audit: the analyzer container has no access to the backend container's stdout, so no runtime log capture is possible without mounting the Docker socket.
- `SE-24` executes the real `backend/src/config/env.ts` with Node type stripping; it proves the startup refusal without starting a second backend container.
- `SE-13` runs against the reference stack, which is served over plain HTTP; the absence of redirect and HSTS is a real observation of that environment, and the same request must be replayed against the HTTPS staging host.
- `SE-18`, `SE-33` and `SE-35` open a read-only MongoDB connection to the Compose database. They report `failed` when the expected records are absent, because a missing collection is not evidence of traceability. `SE-28` uses the same driver only to delete the throwaway account it created.
- `SE-27` and `SE-28` send failed logins. `SE-27` uses a random non-existent email, so no real account is concerned; `SE-28` creates a unique account, locks it if the application implements lockout, and deletes it in `finally`.
- `SE-07` creates a second throwaway student and their project through the real API, then probes read/delete access from the test student to these foreign resources and cleans both up in `finally` (`mongo_probe.mjs` modes `fixtures` / `delete-project` / `delete-task`).
- `SE-10` uploads a minimal PDF through the real multipart endpoint, re-reads the served file with the test user token, checks the `Content-Disposition` / `X-Content-Type-Options` headers, then deletes the report record and the stored file.
- `SE-19` creates throwaway tasks through the real task endpoints and drives the status transitions (`TODO -> DONE`, `TODO -> INPROGRESS`, `INPROGRESS -> TODO`); illegal transitions must be refused, the legal one is the witness.
- `SE-20` creates a task whose title carries a `<script>` payload, generates the real global HTML report and looks for the raw or the escaped payload in the response.
- `SE-03`, `SE-05`, `SE-07`, `SE-08`, `SE-10`, `SE-11`, `SE-18`, `SE-19`, `SE-20`, `SE-22` and `SE-26` report `skipped`, not `error`, when `MEASUREMENT_TEST_*` accounts or the seeded project/sprint/user story are absent. Missing configuration is a prerequisite gap; a supplied account that fails a check stays `failed` or `error`. This keeps the CI static-analysis stage green on a fork without the measurement secrets, while the report states exactly which rows could not run.

## Human measures and unmeasurable tools

- The acceptance measures `LE-1` (learnability), `AC-1` (SUS) and `AC-2` (task success rate) are not automated: they require human testers, a stopwatch, a SUS questionnaire and an observation sheet. They are kept out of the automated registry and out of the report.
- `SE-15`, `SE-29` and `SE-30` are executed automatically by the same single command as the rest of the phase: their tools run as Compose dependencies of `analyse` (profile `measure`). No separate script is required.
- `CODE-02` is produced by a temporary SonarQube Community Build + SonarScanner scan, then the runner maps active TypeScript rule CWEs and open issues against `iso5055-cwes.json`. It reports standard coverage per characteristic and only claims a partial CWE-based view, not ISO/IEC 5055 conformance.

## SE-15 / SE-29 / SE-30 / CODE-02 automation

- The only command is `docker compose --profile measure run --build --rm analyse`. Compose starts `security-semgrep`, `security-trivy-backend`, `security-trivy-frontend`, `security-zap` (plus `staging`, Caddy HTTPS), and the SonarQube scan as `depends_on` services with `condition: service_completed_successfully`, then runs `analyse`.
- `SE-29` runs the official Semgrep image (`p/owasp-top-ten`, `p/nodejs`, `p/typescript`) and writes `docs/mesures/v0/security/semgrep.json`.
- `SE-15` runs the official Trivy image against `pfe-manager-backend:latest` and `pfe-manager-frontend:latest` through the Docker socket and writes `trivy-backend.json` / `trivy-frontend.json`. It never falls back to `npm audit`.
- `SE-30` runs `zap-baseline.py` against `https://staging.local:8443` (Caddy with an internal certificate) and writes `zap.json` / `zap.html`. The host is a FQDN because ZAP/Java only sends SNI for dotted names, and Caddy cannot select a certificate without SNI. The `10116` alert ("ZAP is Out of Date") describes the scanner, not the target, and is excluded from the application findings.
- `CODE-02` scans `backend/src` and `frontend/src` with SonarQube Community Build, then stores its active TypeScript rules and open issues in `sonarqube.json`. The CWE mapping file is from the MIT-licensed `sonarqube-iso5055` project (source and standard references are recorded in the file). SonarQube is not an ISO/IEC 5055 conformant analyzer; the result is a partial mapping, and rule/CWE overlap does not prove the standard detection pattern was implemented.
- `SE-15`, `SE-29`, `SE-30` read only these real artefacts. A missing or unreadable artefact keeps the measure `failed` with an explicit message; it is never `passed`, `skipped` or `error`.
- `CODE-02` reads its real SonarQube export. A missing or unreadable scan artifact keeps the measure `failed` with an explicit message.
- No Python dependency is added to `measurement/`, and `backend/` / `frontend/` are not modified.

## Baseline

For the Phase 2 baseline, run against the frozen `v0-baseline` checkout. Review `run.commit`, `run.tag`, and `run.application_worktree_clean` before treating a report as the baseline.
