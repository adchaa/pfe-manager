# Utilisation de l’intelligence artificielle dans le projet

L’équipe a utilisé des outils d’intelligence artificielle comme aide au travail sur ce projet de DevOps et de qualité logicielle. Leur utilisation a accompagné les activités prévues dans le sujet et la démarche DMAIC : comprendre le projet et ses exigences, analyser la qualité et les pratiques DevOps, préparer des améliorations, puis contribuer à leur mise en œuvre et à leur documentation.

## Utilisation selon les phases DMAIC

Le sujet organise le projet en cinq phases — Define, Measure, Analyze, Improve et Control — et demande d’intégrer les volets qualité et DevOps dans chaque phase. L’IA a servi d’assistance à différents travaux de cette démarche :

### Define

L’IA a aidé à parcourir le sujet, à clarifier ses exigences et à les relier au périmètre, au contrat qualité et aux livrables du dépôt. Les choix de périmètre et les objectifs ont été examinés par l’équipe.

### Measure

L’IA a aidé à relire la description des mesures, les scripts et configurations qui les exécutent, ainsi que leur documentation. Les valeurs et statuts ont été établis à partir des outils et artefacts du projet ; une suggestion de l’IA n’a pas été traitée comme une mesure.

### Analyze

L’IA a servi à examiner des résultats, documents et éléments du dépôt, à signaler des incohérences possibles et à proposer des pistes d’analyse. L’équipe a confronté ces pistes aux données et au contexte du projet avant de les retenir.

### Improve

L’IA a proposé des améliorations et a aidé à générer ou compléter du code et des scripts. Elle a aussi contribué à la revue de ces changements. L’équipe a adapté et corrigé les propositions pour les rendre cohérentes avec l’application, ses contraintes de qualité et son industrialisation DevOps.

### Control

L’IA a aidé à relire des workflows CI/CD, des scripts, des contrôles qualité et de sécurité, ainsi que la documentation associée. Le fonctionnement des contrôles et les résultats publiés ont été vérifiés par l’équipe à partir du dépôt et des artefacts disponibles.

Ces usages ont fourni une assistance à l’équipe. Les propositions générées n’ont pas été considérées comme correctes par défaut et leur présence dans le dépôt ne remplace pas la responsabilité des membres du projet.

## Vérification et responsabilité de l’équipe

Les membres de l’équipe ont examiné les propositions de l’IA, vérifié leur pertinence au regard du sujet et du fonctionnement réel du projet, audité le code, les scripts et les autres éléments concernés, puis modifié ou corrigé les contenus lorsque cela était nécessaire. Les changements retenus ont été intégrés sous la responsabilité de l’équipe.

Les résultats de mesures, les choix techniques, les conclusions et les livrables restent donc ceux de l’équipe. La validation humaine a porté, selon le contenu concerné, sur la cohérence avec les exigences du projet, la compatibilité avec l’existant, l’exécution ou le comportement attendu, ainsi que l’exactitude de la documentation.

Cette déclaration décrit l’usage général de l’IA comme outil d’assistance au cours du projet ; elle ne signifie pas que chaque fichier ou chaque modification a été généré par l’IA.

## Regard critique sur l’usage de l’IA

L’IA a accéléré certaines tâches d’analyse, de rédaction, de génération de code et de revue. Elle a aussi aidé à repérer des points à examiner. Cet apport reste utile seulement lorsque l’équipe peut confronter les propositions au code, aux exigences et aux résultats observables du projet.

L’IA ne connaît pas toujours tout le contexte du dépôt : elle peut proposer une modification incompatible avec l’architecture existante, manquer une dépendance entre scripts et configuration, ou suggérer du code qui semble correct sans respecter les contraintes de sécurité et de qualité. Une revue automatisée peut également donner une impression trompeuse de couverture : elle ne prouve ni l’absence de défauts, ni la conformité à une norme, ni le bon fonctionnement en production. Les explications et références proposées peuvent être incomplètes ou inexactes, et le code généré peut introduire des erreurs subtiles ou des comportements que les tests existants ne couvrent pas.

Pour ces raisons, l’IA n’a pas été utilisée comme autorité pour décider de la qualité du projet. Ses suggestions ont servi de pistes de travail ; l’équipe devait les vérifier, les adapter au contexte, les auditer et les corriger avant de les retenir. Les tests, les mesures reproductibles, les revues humaines et la confrontation aux exigences du sujet restent indispensables. Une proposition non vérifiée ne constitue ni une preuve de qualité ni un résultat de mesure.

Enfin, le recours à l’IA peut réduire le temps consacré à comprendre directement une partie du code si ses propositions sont acceptées trop vite. L’équipe doit donc pouvoir expliquer les changements retenus, leurs effets et leurs limites. La responsabilité de cette compréhension et des décisions finales appartient aux membres du projet.

## Exemple concret : contrôle des images Docker

Le tableau de bord v0/v1 fournit un exemple de limite qu’un contrôle automatisé a rendue visible. Trivy a relevé 147 vulnérabilités HIGH ou CRITICAL dans les images au baseline, puis encore 138 dans la version finale, alors que la cible du contrat qualité est zéro. Le tableau de bord indique que le passage à un utilisateur non-root et au build multi-stage n’a pas supprimé les vulnérabilités de l’image de base Node, qui était restée inchangée. Le scan a donc montré que ces améliorations ne suffisaient pas et que l’image de base devait aussi être mise à jour puis reconstruite.

Cet exemple illustre pourquoi les scripts, Dockerfiles et résultats doivent être confrontés aux contrôles réels du pipeline : une amélioration qui paraît pertinente peut laisser un risque important en place. Les artefacts du projet documentent le constat Trivy, mais ne permettent pas d’établir que cette configuration précise avait été proposée par l’IA. Nous ne lui attribuons donc pas cette erreur ; l’exemple montre le rôle du pipeline dans la vérification du travail, pas une provenance IA qui n’est pas tracée.
