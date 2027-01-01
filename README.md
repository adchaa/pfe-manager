# Quality project

## Règles qualité et contribution 

En bref : on ne pousse jamais directement sur `develop` ni `main`, on passe par une pull request relue, et la CI doit être verte.

### Branches

| Branche | Rôle |
| --- | --- |
| `main` | référence de production |
| `develop` | intégration ; cible des PR de travail et de Dependabot |
| `feature/*`, `refactor/*` | une branche par action, créée depuis `develop` |

Règles attendues sur `main` et `develop` (elles se configurent dans GitHub, **Settings → Branches**, et ne sont pas versionnées dans ce dépôt) :

- pull request obligatoire, aucun push direct ;
- au moins une relecture approuvée, avec commentaire, par un autre membre ;
- contrôles requis : `Build — backend (TypeScript compilation)`, `Build — frontend (Vite packaging)`, `Test — unit (backend)`, `Test — integration (backend)`, `Test — coverage report (backend)`, `Static analysis — phase 2 measurements`, `Security gate — DevSecOps`.

Renommer un job de la CI oblige à mettre à jour ces contrôles requis.

### Ce qui fait échouer la CI

La CI s'exécute sur chaque PR et sur chaque push vers `main` ou `develop`.

| Contrôle | Seuil bloquant |
| --- | --- |
| Compilation backend (`tsc`), packaging frontend (Vite) | aucune erreur |
| Tests unitaires et d'intégration (backend) | tous passent |
| Couverture globale | lignes, instructions, fonctions ≥ 30 % ; branches ≥ 20 % |
| Couverture des lignes par service | `task.service` ≥ 70 %, `meeting.service` ≥ 70 %, `htmlReport.service` ≥ 55 % |
| Suite de mesures | aucune mesure ne plante (`error`) |
| Accessibilité `IN-1` (contraste), `IN-4` (320 px) | pas de statut `failed` |
| Quality Gate : `SE-14` (`npm audit`) | 0 vulnérabilité `high` ou `critical` |
| Quality Gate : non-régression | aucune mesure moins bonne que la référence |

Les seuils de couverture sont dans [`backend/vitest.config.mts`](backend/vitest.config.mts).

### Le Quality Gate

C'est le script [`measurement/gate.py`](measurement/gate.py), et non le Quality Gate de SonarQube. Il compare le rapport de la CI à la référence [`docs/mesures/best/measurements.json`](docs/mesures/best/measurements.json). Il passe au rouge si :

- `SE-14` n'est pas `passed` ;
- le statut d'une mesure se dégrade (`passed` → `failed`, ou → `error`) ;
- une métrique recule (plus de vulnérabilités, moins de conformité, etc.) ;
- une mesure présente dans la référence disparaît du rapport.

Tolérances pour le bruit de mesure : LCP 500 ms, score Lighthouse 5 points, CVE des images (`SE-15`) 50, Semgrep (`SE-29`) 5, ZAP (`SE-30`) 2, slowloris (`SE-31`) 10 s. Le détail est dans `METRIC_SPECS`.

### Contrôles de sécurité

| ID | Contrôle | Effet |
| --- | --- | --- |
| `SE-14` | dépendances npm (`npm audit`) | **bloquant** |
| `SE-01` | secrets dans l'historique Git (Gitleaks) | avertissement + non-régression |
| `SE-15` | CVE des images Docker (Trivy) | avertissement + non-régression |
| `SE-29` | analyse statique (Semgrep) | avertissement + non-régression |
| `SE-30` | scan dynamique (OWASP ZAP) | non-régression |

Dependabot propose chaque lundi des mises à jour npm (backend et frontend) vers `develop`. Exceptions et conditions de passage en bloquant : [`docs/securite/devsecops.md`](docs/securite/devsecops.md). Liste des exigences : [`docs/contrat-qualite.md`](docs/contrat-qualite.md).

### Ce que la CI ne protège pas encore

Ces points restent à la charge de l'auteur et du relecteur :

- **Mesures absentes de la référence.** La référence actuelle a été produite sans comptes de test : 24 mesures y sont `skipped`, dont `IN-1`, `IN-4` et les contrôles d'accès (`SE-07`). La non-régression ne les couvre pas tant qu'elle n'est pas régénérée.
- **Mesures `skipped` dans un run.** Elles ne bloquent pas : une CI verte ne prouve pas qu'elles ont été exécutées.
- **Vérifications hors CI.** Lint frontend, vérification TypeScript stricte du frontend (erreurs préexistantes), formatage Prettier, tests frontend (il n'y en a pas).
- **Failles connues et ouvertes.** Voir le [tableau de bord](docs/tableau-de-bord.md), notamment `SE-23` (rôle choisi à l'inscription) et `SE-20` (XSS dans les rapports).
- **Déploiement.** `cd.yml` se déclenche sur `main`, mais ses jobs ne s'exécutent que pour `feature/cd` (réglage temporaire) : une fusion dans `main` ne déploie rien.

### Contribuer

1. Créer la branche depuis `develop` à jour :
   ```sh
   git switch develop && git pull
   git switch -c feature/ma-modification
   ```
2. Coder en suivant les conventions [backend](backend/CONTRIBUTING.md) ou [frontend](frontend/CONTRIBUTING.md). Ajouter les tests avec le code.
3. Vérifier avant de pousser (Node 24, comme la CI) :
   ```sh
   (cd backend && npm ci && npm run build && npm run test:coverage && npm audit --audit-level=high)
   (cd frontend && npm ci && npm exec -- vite build && npm run lint && npm audit --audit-level=high)
   ```
   Le lint peut signaler des erreurs déjà présentes : ne pas en ajouter.
4. Pour une modification sensible (sécurité, Docker, dépendances, interface), lancer aussi la suite complète et le gate :
   ```sh
   docker compose --profile measure run --build --rm analyse
   python3 measurement/gate.py docs/mesures/v0/measurements.json --reference docs/mesures/best/measurements.json
   ```
   La suite réécrit des fichiers dans `docs/mesures/v0/` : ne pas les commiter avec votre modification.
5. Commiter avec un préfixe : `feat:`, `fix:`, `refactor:`, `test:`, `ci:`, `docs:` ou `chore:`.
6. Ouvrir une PR **courte** vers `develop`, obtenir une relecture, fusionner quand la CI est verte.

À ne jamais faire : commiter un secret, un `.env` ou une réponse HTTP brute (un jeton reste dans l'historique) ; baisser un seuil ou modifier la référence à la main pour obtenir du vert.

**Si le gate est rouge,** les lignes `::error::` du job `Security gate — DevSecOps` nomment la mesure et la valeur en cause : corriger la régression. Si le recul est légitime, ou après une amélioration à verrouiller, remplacer la référence par le rapport d'un run CI (artefact `phase2-measurements`) dans une PR dédiée et justifiée.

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
