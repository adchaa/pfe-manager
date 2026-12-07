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

Unit tests cover the hotspots `task.service`, `meeting.service`, and `htmlReport.service`. Integration tests exercise the Express application (`app.ts`) and the report routes. Coverage is written to `backend/coverage/` (ignored by Git) and is meant to be published as a pipeline artefact; the `json-summary` reporter produces `coverage/coverage-summary.json` for the CI. `npm run test:coverage` fails when coverage drops below the targets declared in [`docs/contrat-qualite.md`](docs/contrat-qualite.md) (`TEST-01`): 30 % of lines globally, 70 % for `task.service` and `meeting.service`, 55 % for `htmlReport.service`.

See [`measurement/AGENTS.md`](measurement/AGENTS.md) for the measurement list, report format, limits, and the rules for adding a new measurement safely.
