# Architecture cible — Google Drive autoritaire, Cloudflare staging éphémère

Statut : proposition d'architecture / documentation uniquement. Aucun secret, déploiement, appel Gateway de production, changement Drive ou import réel n'est effectué par ce document.

## 1. Décision d'architecture

Google Drive reste le dépôt canonique et durable des bibliothèques ARENA. Cloudflare n'est pas une seconde bibliothèque et ne doit pas devenir la source de vérité des assets.

- Google Drive : stockage maître des assets, projets, bibliothèques, environnements et archives.
- GitHub : code source, versions, tests, orchestration CI et runners éphémères.
- Cloudflare R2 : zone tampon technique à durée limitée, uniquement pour les transferts et traitements qui ont besoin d'un objet intermédiaire.
- Cloudflare Worker : API de contrôle légère (authentification, autorisations, émission d'URLs présignées, état des jobs). Il ne traite pas les fichiers lourds en mémoire.
- Cloudflare D1 : facultatif, uniquement pour un registre opérationnel de jobs/idempotence/leases si un besoin démontré apparaît. Il ne remplace ni le catalogue canonique Drive ni les manifestes ARENA.

## 2. Règle de propriété des données

Un asset n'est considéré comme durablement enregistré que lorsqu'il existe dans le dossier Drive canonique attendu et que son identifiant Drive, sa taille et son SHA-256 ont été vérifiés.

R2 ne contient que des copies de travail temporaires. Les objets temporaires utilisent des préfixes séparés, par exemple :
- staging/inbound/
- staging/processing/
- staging/outbound/

Une règle R2 Lifecycle doit expirer les objets temporaires selon une durée documentée. La suppression automatique R2 peut prendre jusqu'à environ 24 heures après l'heure d'expiration. Le système doit aussi prévoir un nettoyage applicatif et tolérer les objets expirés ou absents.

Aucun objet de staging ne doit être référencé comme emplacement canonique d'un asset.

## 3. Cycle d'un traitement

1. GitHub Actions démarre un runner éphémère et installe les outils requis pour ce job.
2. Le job demande à l'API de contrôle une autorisation de traitement et un identifiant de job.
3. Le connecteur Google Drive lit le fichier source via une API Drive autorisée. Les transferts volumineux doivent utiliser les mécanismes de téléchargement en flux et/ou de reprise adaptés.
4. Si un transfert intermédiaire est utile, une URL R2 à durée limitée est émise ; le fichier est déposé dans le préfixe staging du job.
5. Le runner télécharge/consomme le fichier en flux, vérifie taille et SHA-256, puis exécute les validateurs/outils du job.
6. Les résultats et rapports sont renvoyés vers le dossier de résultats autorisé sur Drive, ou conservés comme artefacts CI temporaires non-canoniques selon la politique du job.
7. L'objet R2 de staging est supprimé après succès/échec lorsque cela est possible, puis supprimé automatiquement par Lifecycle en filet de sécurité.
8. Le runner est détruit à la fin du workflow. Aucun stockage local du runner n'est présumé persistant.

## 4. Ce que Cloudflare ne fait pas

- Ne conserve pas la bibliothèque 3D principale.
- Ne remplace pas les dossiers, identifiants ou conventions Drive.
- N'exécute pas Blender dans un Worker.
- Ne fournit pas un disque local persistant au Worker.
- Ne doit pas recevoir les secrets Google Drive dans le code source.
- Ne doit pas exposer les objets staging publiquement.

Le calcul lourd est exécuté sur GitHub Actions (ou un autre moteur de calcul explicitement validé), pas dans le Worker. Les Workers sont limités en mémoire et en CPU ; ils doivent rester une couche de contrôle.

## 5. Intégration Google Drive : conditions bloquantes

L'intégration doit utiliser un accès Google Drive explicitement autorisé et limité aux dossiers nécessaires. Aucun identifiant OAuth, refresh token, clé de service ou URL de session ne doit être commité.

Le Gateway Apps Script historique n'est pas présumé compatible : sa limite documentée de matérialisation et l'absence d'un endpoint TEST séparé interdisent de le réutiliser pour les gros fichiers. Il ne faut jamais rediriger les tests vers le Gateway de production.

Avant toute intégration réelle, il faut :
- déterminer le mode d'autorisation Google disponible et son périmètre exact ;
- confirmer le dossier Drive racine autorisé et les opérations permises ;
- privilégier les téléchargements en flux et les transferts Drive resumable pour les gros fichiers ;
- commencer en lecture seule ;
- faire un test sur une copie de test explicitement autorisée ;
- n'activer les écritures Drive qu'après validation explicite et tests dédiés.

## 6. Sécurité et garde-fous

- Deny-by-default ; aucune permission Drive implicite.
- Secrets exclusivement dans les secrets GitHub / secrets Cloudflare appropriés.
- URLs présignées à courte durée, limitées à un seul objet et une seule opération.
- R2 staging privé, jamais de bucket public.
- Noms de clés générés côté serveur ; pas de chemins fournis librement par l'utilisateur.
- SHA-256 vérifié à l'entrée et à la sortie.
- Limites de taille, quotas, concurrence et durée.
- Idempotence des jobs et reprise sûre après interruption.
- Aucun dépassement de quota ne doit déclencher une dépense non autorisée ; le job doit échouer proprement.
- Journalisation sans tokens, URL présignées ni données sensibles.
- Droits/provenance inconnus restent inconnus et bloquent tout usage commercial/production selon les règles existantes.

## 7. Étapes d'implémentation proposées

A. Spécification et contrats (ce document).
B. Worker de contrôle minimal, sans accès Drive et sans déploiement automatique.
C. Bucket R2 privé de staging, règles Lifecycle et test d'expiration sur objets factices.
D. Connecteur Drive TEST en lecture seule, sans passer par le Gateway de production.
E. Pipeline GitHub Actions : Drive -> runner éphémère -> validation -> rapport.
F. Option de transit R2 uniquement si elle apporte un bénéfice mesuré ; sinon transfert direct Drive vers runner.
G. Écriture de rapports vers Drive seulement après autorisation distincte.
H. Test de bout en bout avec l'asset pilote, sans modifier l'original.

## 8. Décision d'optimisation importante

R2 n'est pas obligatoire pour chaque traitement. Si GitHub Actions peut télécharger directement depuis Drive de manière fiable, le chemin direct est plus simple et évite une copie supplémentaire. R2 est activé seulement pour les transferts interrompables, les échanges entre jobs, le cache temporaire ou les traitements qui en ont réellement besoin.

## 9. État de la preuve

Le test Stage 12 déjà réussi prouve le téléchargement du pilote et le fonctionnement de l'importer dans un espace local éphémère du runner GitHub. Il ne prouve ni stockage R2, ni intégration Drive API authentifiée, ni persistance Drive modifiée, ni déploiement Cloudflare.

Sources techniques à vérifier au moment de l'implémentation :
- Cloudflare R2 object lifecycle : https://developers.cloudflare.com/r2/buckets/object-lifecycles/
- Cloudflare Workers limits : https://developers.cloudflare.com/workers/platform/limits/
- Google Drive uploads (resumable) : https://developers.google.com/workspace/drive/api/guides/manage-uploads
- Google Drive downloads : https://developers.google.com/workspace/drive/api/guides/manage-downloads
