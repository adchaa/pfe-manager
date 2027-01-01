# Contrôles de sécurité du pipeline (4.7)

Quatre contrôles sont exécutés par le job `static-analysis`, puis évalués par le
job `security-gate` de `.github/workflows/ci.yml`.

| Mesure | Outil | Portée | État |
| --- | --- | --- | --- |
| SE-14 | `npm audit --package-lock-only --audit-level=high` | lockfiles backend et frontend | **bloquant** |
| SE-01 | Gitleaks `git --log-opts=--all` | tout l'historique de toutes les branches | rapport |
| SE-15 | Trivy `HIGH,CRITICAL` | images backend et frontend | rapport |
| SE-29 | Semgrep `p/owasp-top-ten`, `p/nodejs`, `p/typescript` | code et Dockerfiles | rapport |

Chaque mesure porte une famille `Security (ISO/IEC 25010 …)` et alimente la
feuille `securite-iso25010` de `docs/contrat-qualite.md`.

## Politique du gate

- `BLOCKING` : le pipeline échoue dès que la mesure n'est pas `passed`.
- `REPORT_ONLY` : `::warning::` seulement. L'identifiant rejoint `BLOCKING`
  quand sa mesure est verte.
- Un identifiant absent du rapport fait échouer le gate : un rapport tronqué ne
  vaut pas un feu vert.
- **Non-régression (phase Control)** : le rapport courant est comparé à la
  meilleure mesure déjà enregistrée pour chaque identifiant (en CI, la
  référence committée `docs/mesures/best/measurements.json` passée via
  `--reference` ; sans option, tous les `docs/mesures/*/measurements.json`). Un
  statut qui se dégrade ou une métrique qui va dans le mauvais sens passe le
  gate au **rouge** et bloque `Publish` ; un résultat identique ou meilleur
  maintient le **vert**. Un nouvel identifiant sans référence est signalé
  `new` sans bloquer. Les mesures `skipped` (prérequis indisponible, par
  exemple secrets de test absents) sont signalées et exclues de la
  comparaison : une absence de prérequis n'est pas une régression. Les métriques
  dépendantes de l'environnement (latences, score Lighthouse, base Trivy,
  règles Semgrep/ZAP) portent une tolérance de bruit explicite dans
  `METRIC_SPECS`.

## Exceptions documentées

| Mesure | Exception | Justification | Fin de l'exception |
| --- | --- | --- | --- |
| SE-01 | `measurement/sonarqube_scan.py` | `token_name = "iso5055-measurement-" + uuid4()` est un nom généré, pas un secret | permanente (faux positif) |
| SE-15 | CVE sans version corrigée dans Debian | aucun correctif disponible côté éditeur | à réévaluer à chaque montée d'image |
| SE-15, SE-29 | passage en bloquant | dépend de l'action 1 (4.4) : images à jour et conteneurs non-root | merge de la 4.4 |
| SE-01 | passage en bloquant | dépend de la purge d'historique, dernière opération du projet | après merge de #12 et de toutes les branches |

## Jeton de test

Le `refreshToken` de `docs/mesures/dev/measurements.json` (commit `7d7f529`)
est signé avec la valeur par défaut publique de `compose.yaml`. Son expiration
ne suffit pas : la valeur de signature doit être retirée du dépôt et fournie par
l'environnement (action 12), puis l'historique doit être purgé quand plus aucune
PR n'est ouverte, y compris la branche `feature/security-quality-measurements`.