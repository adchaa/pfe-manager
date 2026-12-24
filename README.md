# Quality project

## Run the application and quality measurements

Prerequisite: Docker with the Compose plugin. From the repository root run:

```sh
docker compose --profile measure run --build --rm analyse
```

Compose builds the backend and frontend images, starts MongoDB, the backend and the frontend, and waits until they are healthy. It then runs the security tools of the `measure` profile (Semgrep, Trivy on both images, OWASP ZAP against an HTTPS staging host, and SonarQube) and stores their artefacts in [`docs/mesures/v0/security/`](docs/mesures/v0/security/). Only after those tools have finished does it run the analyzer, which writes the JSON result to [`docs/mesures/v0/measurements.json`](docs/mesures/v0/measurements.json).

The SonarQube result includes a partial CWE-based view of ISO/IEC 5055. SonarQube is not a conformant ISO/IEC 5055 analyzer; the report includes active-rule coverage to show what the scan can assess.

Open the frontend at <http://localhost:8080>. The stack remains running after the analyzer exits. Stop the containers with:

```sh
docker compose down
```

The database data stays in a named Docker volume. To remove it too, run `docker compose down -v`.

A `.env` file is optional for the stack itself. Copy `.env.example` to `.env` to set the port and the test accounts used by the protected measurements; without those accounts, the corresponding measurements report `skipped`. The demonstration dataset lives in the local MongoDB volume and is not recreated from Git alone.

## Backend tests

The backend uses Vitest. From `backend/` run:

```sh
npm ci
npm test
npm run test:coverage
```

Unit tests cover the hotspots `task.service`, `meeting.service`, and `htmlReport.service`. Integration tests exercise the Express application (`app.ts`) and the report routes. `npm test` runs everything; `npm run test:unit` and `npm run test:integration` run each layer separately, as the pipeline does. Coverage is written to `backend/coverage/` (ignored by Git) and is meant to be published as a pipeline artefact; the `json-summary` reporter produces `coverage/coverage-summary.json` for the CI. `npm run test:coverage` fails when coverage drops below the targets declared in [`docs/contrat-qualite.md`](docs/contrat-qualite.md) (`TEST-01`): 30 % of lines globally, 70 % for `task.service` and `meeting.service`, 55 % for `htmlReport.service`.

## Continuous integration

[`.github/workflows/ci.yml`](.github/workflows/ci.yml) runs on every push to `main` and `develop`, on every pull request, and on manual dispatch. Jobs are chained with `needs`, so a failing stage stops the following ones.

| Stage | Jobs | What runs |
| --- | --- | --- |
| 1. Build | `Build — backend (TypeScript compilation)`, `Build — frontend (Vite packaging)` | `npm ci`, `tsc` for the backend, `vite build` for the frontend |
| 2. Tests | `Test — unit (backend)`, `Test — integration (backend)`, `Test — coverage report (backend)` | unit tests first, then integration tests, then the same suite with coverage and the `TEST-01` thresholds |
| 3. Static analysis | `Static analysis — phase 2 measurements` | `docker compose --profile measure run --build --rm analyse`, the same command as the local measurement run |
| 4. Quality gate | `Security gate — DevSecOps` | `python3 measurement/gate.py phase2/measurements.json`: blocking security controls plus regression check against the best previous measurement |
| 5. Publish | `Publish — build artifacts` | bundles `backend/dist` and `frontend/dist` into `pfe-manager-<sha>.tar.gz` |

The quality gate is blocking. The pipeline is **green** only when every blocking security control passes and no measurement degrades compared with the committed CI baseline `docs/mesures/best/measurements.json` (CI passes it with `--reference`): the same result keeps it green, an improvement keeps it green, and any worse status or metric turns it **red** and stops `Publish`. Skipped measurements (missing prerequisites such as test credentials) are reported and excluded from the comparison, and noisy environment-dependent metrics carry explicit tolerances in `METRIC_SPECS`. To check a report locally against a chosen reference run `python3 measurement/gate.py <report.json> --reference <best.json>`; without `--reference` the gate compares against all `docs/mesures/*/measurements.json`, and `--history <dir>` points that lookup at another directory.

Published artefacts: `build-artifacts` (release bundle, 14 days), `backend-coverage` (`coverage-summary.json`, `lcov`), and `phase2-measurements` (`docs/mesures/v0/measurements.json` plus the security tool outputs).

The measurement job needs the test accounts for the protected checks. Add `MEASUREMENT_TEST_EMAIL`, `MEASUREMENT_TEST_PASSWORD`, `MEASUREMENT_SUPERVISOR_EMAIL`, `MEASUREMENT_SUPERVISOR_PASSWORD`, `MEASUREMENT_SUPERVISOR2_EMAIL` and `MEASUREMENT_SUPERVISOR2_PASSWORD` as repository secrets; without them, the related measurements report `skipped`. The job fails only when a measurement itself errors, not when a target is `failed`.

The frontend build packages the UI with Vite, like `frontend/Dockerfile`, because the current baseline has pre-existing strict TypeScript errors. That gap is reported, not hidden: the Dockerfile documents it, and the strict check is not used as a blocking gate yet.

See [`measurement/AGENTS.md`](measurement/AGENTS.md) for the measurement list, report format, limits, and the rules for adding a new measurement safely.
