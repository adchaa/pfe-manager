# Tableau de bord avant / après

- **v0-baseline** : commit `a13eb81`, 2026-12-05
- **v1-final** : commit `9a9f120`, 2026-12-26
- Mêmes outils et mêmes paramètres que v0 (services du profil `measure`). En v1, les scanners ont été lancés l'un après l'autre, puis `analyse`, car Semgrep et SonarQube en parallèle faisaient planter Docker Desktop (WSL).

| Caractéristique ISO | Métrique | v0-baseline | v1-final | Cible | Cible atteinte ? | Justification |
|---|---|---|---|---|---|---|
| Toutes | Mesures conformes | 23 / 53 | 25 / 53 | Hausse | Conforme | |
| Maintenabilité | Dette technique : problèmes SonarQube ouverts | 56 | 4 | Baisse | Conforme |  |
| Maintenabilité | LCOM moyen | Non mesuré | Non mesuré | – | – | Famille orientée objet non retenue : code surtout fonctionnel, CK ignorerait 81 % des lignes |
| Fiabilité | Couverture de tests (Vitest) | 0 % (aucun test) | Non mesurée | ≥ 30 % | – | |
| Sécurité | Dépendances HIGH/CRITICAL (npm audit) | 36 | 2 | 0 | Non conforme | La mise à jour des dépendances a ramené les 36 failles à 0 (mesure intermédiaire du 7 décembre). Les 2 restantes sont des failles CRITICAL du pilote mongodb (GHSA-qmhq-mh7j-xr7c, GHSA-77w5-j825-v4qm) publiées ensuite. Correction : passer à mongoose 9, version majeure à valider par les tests. |
| Sécurité | CVE HIGH/CRITICAL des images (Trivy) | 147 | 140 | 0 | Non conforme | Utilisateur non root et build multi-stage faits, mais image de base Node inchangée : le non-root ne retire aucune CVE et de nouvelles CVE ont été publiées. Il aurait fallu passer à une image de base minimale à jour et reconstruire. |
| Sécurité | Analyse statique ERROR/HIGH (Semgrep) | 3 | 1 | 0 | Non conforme | Les Dockerfiles de l'application sont corrigés. La dernière alerte porte sur measurement/Dockerfile (outil de mesure), laissé en root car il écrit dans le dépôt monté. |
| Sécurité | Secrets dans l'historique Git (Gitleaks) | 7 | 1 | 0 | Non conforme | 7 secrets ramenés à 1 : il reste un refreshToken de test dans un ancien rapport de mesure commité (docs/mesures/dev, commit 7d7f529), issu d'une base locale jetable et expiré. Il aurait fallu ne jamais commiter de réponse HTTP brute ; correction : l'ignorer dans .gitleaksignore après vérification. |
| Sécurité | Rôle choisi par le client (SE-23) | Non conforme | Non conforme | Refusé | Non conforme | Faille critique identifiée hors Pareto, correction non livrée faute de temps : imposer le rôle ETUDIANT côté serveur et créer les comptes encadrants par un administrateur. |
| Sécurité | XSS stocké dans les rapports (SE-20) | Non conforme | Non conforme | 0 non échappé | Non conforme | Correction non livrée : échapper les champs texte dans htmlReport.service.ts, avec un test de non-régression. React échappe à l'affichage, mais la donnée reste non échappée côté serveur. |
| Sécurité | Validation d'encadrant traçable (SE-35) | Conforme | Non conforme | 100 % | Non conforme | Recul dû aux données, pas au code : le jeu de démonstration ne contient aucune validation et la mesure refuse une collection vide. Il aurait fallu un script de données versionné contenant une validation. |
| Fiabilité | Erreur 500 sur requête de 1 Mo (SE-12) | 500 | 413 | 413 | Conforme |  |
| Capacité d'interaction | Violations de contraste (IN-1) | 20 | 0 | 0 | Conforme |  |
| Capacité d'interaction | Écrans qui débordent à 320 px (IN-4) | 2 | 0 | 0 | Conforme |  |
| Capacité d'interaction | Violations axe graves sur la page de connexion (WEB-01) | 0 | 1 | 0 | Non conforme | Effet de bord de la correction du contraste (IN-1) : la couleur des liens « Sign up » / « Login » est maintenant trop proche du texte voisin (règle axe link-in-text-block). Correction : souligner ces liens en permanence (underline au lieu de hover:underline). |
| Capacité d'interaction | Score d'accessibilité Lighthouse (IN-2) | 98 | 93 | ≥ 90 | Conforme |  |
| (processus) | Fréquence de déploiement (DORA) | Manuel / ponctuel (< 1/mois) | Automatisé via CI/CD | ≥ 1 par semaine | Conforme |  |
| (processus) | Délai de mise en production (DORA) | 175.8h (~7.3 jours) | 339.5h (~14.1 jours) | < 24 h | Non conforme | Mesuré sur tout l'historique Git, y compris les grosses branches des phases 1 à 3. Il aurait fallu des PR courtes dès le début ; la mesure ne distingue pas les PR récentes. |
| (processus) | Taux d'échec des changements (DORA) | 50% | 15% | ≤ 15 % | Conforme |  |

Une cible non atteinte est justifiée dans la colonne de droite : cause, et ce qu'il aurait fallu faire.

## Annexe : les 53 mesures

| ID | Mesure | Famille | Cible | v0-baseline | v1-final | Évolution |
|---|---|---|---|---|---|---|
| STACK-01 | Running frontend, backend API, and API proxy | Product quality / integration | Frontend 200; backend rejects invalid login payload; same rejection through frontend proxy | Conforme | Conforme | = |
| SE-14 | High and critical npm dependency vulnerabilities | Security (ISO/IEC 25010 integrity) | 0 high and 0 critical | Non conforme |  conforme | = |
| SE-01 | Secrets in Git history | Security (ISO/IEC 25010 confidentiality) | 0 findings across all refs | Non conforme | Non conforme | = |
| WEB-01 | Login journey, accessibility, responsiveness, and LCP | Interaction capability / web quality | Journey passes; 0 serious/critical axe violations; no overflow at 320px; LCP <= 2500ms | Conforme | Non conforme | Recul |
| CODE-01 | Taille du code source TypeScript (ISO 5055) | ISO 5055 (Code Size & Architecture) | ~21 300 lignes de code TypeScript (estimation phase Define) | Conforme | Conforme | = |
| CODE-02 | SonarQube issues mapped to ISO/IEC 5055 | ISO 5055 (Security, Reliability, Performance Efficiency, Maintainability) | 0 open SonarQube issues mapped to ISO/IEC 5055 CWEs | Conforme | Conforme | = |
| SE-06 | En-têtes HTTP de sécurité (CSP, nosniff, HSTS) | Security (ISO/IEC 25010 confidentiality) | Présence obligatoire de X-Content-Type-Options et Content-Security-Policy | Non conforme | Non conforme | = |
| SE-21 | Protection des routes privées (Rejet 401) | Security (ISO/IEC 25010 authenticity) | 100% des routes privées protégées rejettent sans token (401 Unauthorized) | Conforme | Conforme | = |
| DORA-01 | Métriques de processus DevOps (4 indicateurs DORA) | Process quality / DORA | Maturité globale High ou Elite (atteinte en phase Improve via CI/CD) | Non conforme | Non conforme | = |
| OP-1 | LCP de chaque écran principal | Capacité d’interaction / Operability | LCP ≤ 2500 ms sur chaque écran mesuré | Conforme | Conforme | = |
| EP-2 | Champs requis avec erreur inline liée au champ | Capacité d’interaction / User error protection | 100 % des champs invalidés avec un message inline lié par aria-describedby | Conforme | Conforme | = |
| IN-1 | Ratio de contraste du texte | Capacité d’interaction / Inclusivity | 0 violation color-contrast ; ≥ 4.5:1 normal et ≥ 3:1 grand texte | Non conforme | Conforme | Corrigée |
| IN-2 | Score Lighthouse Accessibility | Capacité d’interaction / Inclusivity | Score Lighthouse Accessibility ≥ 90 sur chaque écran mesuré | Conforme | Conforme | = |
| IN-4 | Débordement horizontal à 320 px | Capacité d’interaction / Inclusivity | 0 débordement horizontal à 320 px sur chaque écran mesuré | Non conforme | Conforme | Corrigée |
| AC-3 | Scénarios E2E UI passants | Capacité d’interaction / Overall acceptance | 100 % des scénarios E2E exécutés passent | Conforme | Conforme | = |
| AR-1 | Vocabulaire de l’interface aligné sur le cahier | Capacité d’utilisation / Appropriateness recognizability | 100 % des 7 termes du cahier et 4/4 statuts affichés | Non conforme | Non conforme | = |
| OP-2 | Interactions pour changer le statut d’une tâche | Capacité d’utilisation / Operability | ≤ 2 interactions pour changer le statut d’une tâche | Conforme | Conforme | = |
| EP-1 | Actions interdites par rôle masquées ou désactivées | Capacité d’utilisation / User error protection | 100 % des cas rôle × écran conformes (création réservée à l’étudiant, validation sur Done uniquement) | Conforme | Conforme | = |
| UE-1 | Confirmation visible après une action d’écriture | Capacité d’utilisation / User engagement | 100 % des actions d’écriture avec confirmation visible | Conforme | Conforme | = |
| IN-3 | Statuts affichés par texte ou icône, pas par la couleur seule | Capacité d’utilisation / Inclusivity | 4/4 statuts affichés par texte ou icône | Conforme | Conforme | = |
| UA-1 | Termes non évidents expliqués par tooltip ou aide | Capacité d’utilisation / User assistance | 100 % des 5 termes non évidents expliqués (tooltip, aria-describedby ou aide) | Non conforme | Non conforme | = |
| SD-1 | Carte de tâche autodescriptive (statut, validation, mise à jour) | Capacité d’utilisation / Self-descriptiveness | 100 % des champs statut, badge de validation et dernière mise à jour affichés en texte | Non conforme | Non conforme | = |
| SE-02 | Secrets dans l'image Docker et le contexte de build | Security (ISO/IEC 25010 confidentiality) | 0 secret | Conforme | Conforme | = |
| SE-04 | JWT et objet utilisateur absents du localStorage | Security (ISO/IEC 25010 confidentiality) | 0 occurrence | Non conforme | Non conforme | = |
| SE-09 | Stack trace et détails internes absents des erreurs en production | Security (ISO/IEC 25010 confidentiality) | 0 champ stack | Conforme | Conforme | = |
| SE-12 | Taille de requête bornée (déni de service) | Security (ISO/IEC 25010 confidentiality) | 100 % → 413 | Non conforme | Conforme | Corrigée |
| SE-16 | Build reproductible à partir du lockfile | Security (ISO/IEC 25010 integrity) | 100 % | Conforme | Conforme | = |
| SE-17 | Validation Zod sur les endpoints d'écriture | Security (ISO/IEC 25010 integrity) | 100 % | Non conforme | Non conforme | = |
| SE-23 | Rôle non choisi par le client à l'inscription (escalade de privilèges) | Security (ISO/IEC 25010 authenticity) | 100 % refusé / ignoré | Non conforme | Non conforme | = |
| SE-24 | Secret JWT ≥ 32 octets, refus de démarrer sinon | Security (ISO/IEC 25010 authenticity) | 100 % | Non conforme | Non conforme | = |
| SE-25 | Politique de mot de passe ≥ 12 caractères + complexité | Security (ISO/IEC 25010 authenticity) | 100 % | Non conforme | Non conforme | = |
| SE-31 | Délais d'attente et résistance au slowloris | Security (ISO/IEC 25010 resistance) | ≤ 30 s | Non conforme | Non conforme | = |
| SE-34 | Logs sans secret ni donnée personnelle en clair | Security (ISO/IEC 25010 accountability) | 0 fuite | Non conforme | Non conforme | = |
| SE-03 | Champs password / refreshToken jamais sérialisés en JSON | Security (ISO/IEC 25010 confidentiality) | 100 % des réponses | Conforme | Conforme | = |
| SE-05 | Cookie refreshToken : HttpOnly + Secure + SameSite=Strict | Security (ISO/IEC 25010 confidentiality) | 100 % conformes | Non conforme | Non conforme | = |
| SE-08 | Énumération de comptes via /api/auth/users/by-email/:email | Security (ISO/IEC 25010 confidentiality) | Réponse neutre, 0 email d'autrui exposé | Non conforme | Non conforme | = |
| SE-11 | Injection NoSQL ($ne, $gt, $where) via body et query | Security (ISO/IEC 25010 confidentiality) | 0 requête acceptée | Conforme | Conforme | = |
| SE-13 | HTTPS forcé et HSTS sur l'environnement de staging | Security (ISO/IEC 25010 confidentiality) | 301 → HTTPS, max-age ≥ 31536000 | Non conforme | Non conforme | = |
| SE-18 | Mot de passe haché bcrypt (cost ≥ 12), jamais en clair | Security (ISO/IEC 25010 integrity) | 0 clair, cost ≥ 12 | Non conforme | Non conforme | = |
| SE-22 | JWT expiré ou signature invalide rejeté | Security (ISO/IEC 25010 authenticity) | 100 % → 401 | Conforme | Conforme | = |
| SE-26 | Rotation et révocation du refresh token (logout) | Security (ISO/IEC 25010 authenticity) | 100 % → 401 | Conforme | Conforme | = |
| SE-32 | Entrées malformées : aucune erreur 500 non maîtrisée | Security (ISO/IEC 25010 resistance) | 0 crash / 0 réponse 500 | Non conforme | Conforme | Corrigée |
| SE-33 | Journal d'audit : acteur + horodatage pour chaque mutation | Security (ISO/IEC 25010 accountability) | 100 % des mutations | Conforme | Conforme | = |
| SE-35 | Validation d'encadrant traçable (acteur, date, décision) | Security (ISO/IEC 25010 non-repudiation) | 100 % | Conforme | Non conforme | Recul |
| SE-07 | IDOR : accès aux ressources d'un autre utilisateur refusé | Security (ISO/IEC 25010 confidentiality) | 100 % → 403 / 404 | Conforme | Conforme | = |
| SE-10 | Fichiers uploadés servis en téléchargement, jamais inline | Security (ISO/IEC 25010 confidentiality) | 100 % attachment + nosniff | Non conforme | Non conforme | = |
| SE-19 | Transitions de statut de tâche : machine à états respectée | Security (ISO/IEC 25010 integrity) | 100 % des transitions interdites refusées | Non conforme | Non conforme | = |
| SE-20 | XSS stocké dans les rapports HTML générés | Security (ISO/IEC 25010 integrity) | 0 contenu non échappé | Non conforme | Non conforme | = |
| SE-27 | Rate limiting sur /api/auth/login (force brute) | Security (ISO/IEC 25010 resistance) | ≤ 5/min/IP, 429 dès la 6e | Non conforme | Non conforme | = |
| SE-28 | Verrouillage progressif après échecs répétés | Security (ISO/IEC 25010 resistance) | Blocage 15 min | Non conforme | Non conforme | = |
| SE-29 | Analyse statique de sécurité (SAST) | Security (ISO/IEC 25010 resistance) | 0 ERROR / HIGH | Non conforme | Non conforme | = |
| SE-15 | CVE HIGH/CRITICAL de l'image Docker | Security (ISO/IEC 25010 integrity) | 0.0 | Non conforme | Non conforme | = |
| SE-30 | Scan dynamique de sécurité (DAST) | Security (ISO/IEC 25010 resistance) | 0 High, 0 Medium | Non conforme | Non conforme | = |
