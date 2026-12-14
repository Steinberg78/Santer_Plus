# Santé Plus — Dossier patient partagé, sécurisé et disponible

Application web multi-sites (Douala & Yaoundé) réalisée en **Python / Django 6** et **MySQL 8**, conforme au
cahier des charges « Réseau de cliniques : dossier patient partagé, sécurisé et disponible » et reprenant
l'identité visuelle de la maquette.

> Environnement de démonstration : **données exclusivement fictives**. Aucune donnée réelle de santé.

---

## 1. Démarrage rapide

Prérequis : Python 3.12+, MySQL 8.0.30+ (serveur `mysqld` et outils `mysql`, `mysqldump`, `mysqlbinlog`, `mysqladmin`).

```powershell
cd santeplus
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt
.venv\Scripts\python manage.py mysql_cluster setup     # 2 serveurs MySQL réels en réplication GTID + base applicative
.venv\Scripts\python manage.py runserver               # développement : http://127.0.0.1:8000
```

Après un redémarrage du poste : `manage.py mysql_cluster start` (rétablit les rôles primaire/réplique).
La configuration se fait dans `.env` (modèle commenté : `.env.example`).

Documentation complète dans `../documentation/` : **Guide utilisateur** (présentation du système et parcours de chaque
module, avec captures d'écran) et **Tutoriel de démarrage**, aux formats Word et PDF.

### Deux modes de réplication

| Mode | Activation | Topologie |
|---|---|---|
| **Natif (recommandé)** | `mysql_cluster setup` (écrit `SANTEPLUS_REPLICATION_MODE=native` dans `.env`) | Nœud A `:3307` primaire → nœud B `:3308` réplique (GTID, SSL, `super_read_only`), bac à sable `:3309`, supervision sur l'instance `:3306` |
| Logique | `SANTEPLUS_REPLICATION_MODE=logical` puis `init_santeplus --reset` | Une seule instance `:3306` : schémas primaire / réplique, journal de changements applicatif |

Les données des nœuds sont stockées dans `%LOCALAPPDATA%\SantePlus\mysql` (hors OneDrive : des fichiers de base de
données ne doivent pas être synchronisés). L'instance MySQL existante (`:3306`, `root`/`root`) n'est pas reconfigurée :
elle héberge uniquement le schéma de supervision (`santeplus_ops`).

### Comptes de démonstration (mot de passe : `SantePlus#2026`)

| Identifiant | Rôle | Site |
|---|---|---|
| `dr.tchoumi`, `dr.fotso` | Médecin | Douala |
| `dr.mballa` | Médecin | Yaoundé |
| `inf.etoa` / `inf.abena` | Infirmier | Douala / Yaoundé |
| `caisse.douala` / `caisse.yaounde` | Caissier | Douala / Yaoundé |
| `admin.reseau` | Administrateur | Douala |
| `direction` | Direction | Douala |

À la connexion, choisissez le **site de rattachement** : il est enregistré sur chaque acte et dans le journal d'audit.

---

## 2. Architecture

```
          Navigateur ── HTTPS ── Caddy / nginx (TLS, HSTS)
                                      │
                     waitress (WSGI) + whitenoise — Django
                                      │ ClusterRouter
        ┌─────────────────────────────┼──────────────────────────────┐
  Nœud A :3307 (primaire)  ── GTID/SSL ──►  Nœud B :3308 (réplique)    Supervision :3306
  binlog ROW, écriture                     super_read_only            sessions, cache, sauvegardes,
                                                                      tests de bascule, événements
                         Bac à sable :3309 — restaurations isolées
```

- **Réplication native** : réplication MySQL GTID asynchrone, chiffrée, avec `log_replica_updates` ; la réplique refuse
  toute écriture au niveau serveur (`super_read_only`, même pour `root`). Tous les nœuds démarrent en lecture seule ;
  seul le nœud désigné primaire est ouvert en écriture.
- **Identifiants sans collision** : `auto_increment_offset` 1 (A) / 2 (B), ce qui permet de réintégrer les saisies faites
  pendant une bascule.
- **Sessions et cache partagés** dans le schéma de supervision (ou Redis via `SANTEPLUS_REDIS_URL`) : ils survivent aux
  redémarrages, aux bascules et fonctionnent avec plusieurs processus.
- **Mode logique** : journal de changements écrit dans la même transaction que la donnée et appliqué dans l'ordre par un
  worker ; même supervision, même assistant de bascule.

---

## 3. Correspondance avec le cahier des charges

| Exigence | Réalisation |
|---|---|
| Authentification (5.1.1, 5.3.1) | Compte nominatif, site de rattachement, message d'erreur neutre, verrouillage 15 min après 5 échecs, limitation par IP, double authentification TOTP, changement de mot de passe imposé, politique de complexité |
| Sessions (6.5) | Expiration après 15 min d'inactivité (avertissement), cookie HttpOnly/SameSite/Secure, session liée au navigateur, stockage persistant partagé |
| Recherche, dossier, actes (5.1.1, 5.3.3–5.3.6) | Identifiant `SP-000124`, résultats limités et journalisés, accès justifié, onglets par rôle, consultations, examens, prescriptions, hospitalisations, soins, facturation, contrôles de cohérence |
| Intégrité | Verrouillage optimiste, `SELECT … FOR UPDATE`, contraintes `CHECK`, détection des homonymes |
| Back office (5.1.2) | Comptes, rôles, sites, référentiels, revue des comptes inactifs |
| Matrice des droits | Habilitations applicatives + rôles SQL `sp_role_*`, vues restreintes, GRANT/REVOKE, droits par colonne |
| Audit | Journal en ajout seul (déclencheurs MySQL) et chaîné SHA-256, vérifiable depuis l'interface |
| Réplication (6.6) | **Deux serveurs MySQL** en réplication GTID ; supervision des fils IO/SQL, du retard, des transactions non appliquées et des erreurs ; reconstruction de la réplique |
| Test de panne (6.6.1) | Assistant en 8 étapes : le processus `mysqld` du primaire est **réellement arrêté**, promotion du nœud B, contrôles, **RTO** et **RPO mesurés** (transactions GTID perdues et âge de la plus ancienne), retour à la normale avec réintégration des transactions orphelines et inversion des rôles |
| Sauvegarde / restauration (6.6) | Sauvegarde complète chiffrée avec point de cohérence GTID, archivage des journaux binaires (≤ 15 min), test de restauration sur instance isolée, **restauration à la seconde près (PITR)** |
| Rapports, tableau de bord | Requêtes paramétrées + `EXPLAIN` + export CSV journalisé ; indicateurs par rôle |
| Hébergement (6.2) | Serveur WSGI waitress, fichiers statiques versionnés et compressés, proxy TLS, services au démarrage, `check --deploy` sans alerte |

---

## 4. Test de bascule (mode natif)

Menu **Continuité de service** (`admin.reseau`) → **Démarrer le test** :

1. relevé des ensembles GTID des deux nœuds ;
2. **arrêt brutal** du processus `mysqld` du nœud A : l'application passe en lecture seule sur le nœud B ;
3. promotion du nœud B (`STOP REPLICA`, `RESET REPLICA ALL`, écriture autorisée) ;
4. contrôle des comptes par rôle, de l'écriture, des déclencheurs et des vues ;
5. comparaison des volumétries attendue et disponible ;
6. réouverture : **RTO** ;
7. **RPO** : transactions de A absentes de B (`GTID_SUBTRACT`) et âge de la plus ancienne, lue dans le binlog de A ;
8. retour à la normale : redémarrage de A, réintégration des transactions orphelines dans B
   (`mysqlbinlog --include-gtids`), rattrapage, gel de B, inversion des rôles, contrôle de cohérence.

Pour observer une perte de données réelle, suspendre la réplication avant l'étape 2
(`STOP REPLICA` sur le nœud B) puis saisir une consultation : elle est comptée dans le RPO puis récupérée à l'étape 8.

---

## 5. Sauvegardes et restauration à une date

- **Complète** : `mysqldump --single-transaction` avec l'ensemble GTID de cohérence, compressée, chiffrée (Fernet/AES),
  empreinte SHA-256.
- **Incrémentale** : `FLUSH BINARY LOGS` puis archivage chiffré des journaux binaires fermés (planifiée toutes les
  15 minutes au plus pour respecter le RPO).
- **Test de restauration** : chargement sur l'instance isolée `:3309`, comparaison ligne à ligne et de l'ensemble GTID.
- **Restauration à une date (PITR)** : dernière sauvegarde complète antérieure + rejeu des journaux binaires archivés et
  en ligne jusqu'à la seconde demandée ; les transactions déjà présentes sont écartées grâce aux GTID, y compris quand
  les journaux proviennent des deux nœuds après une bascule. Résultat consultable sur `127.0.0.1:3309`, base `santeplus`.

```powershell
.venv\Scripts\python manage.py backup --restore-test
.venv\Scripts\python manage.py backup --incremental
.venv\Scripts\python manage.py restore_backup --pitr "2026-12-12 21:25:25"
```

---

## 6. Mise en production

1. Copier `deploy/env.production.example` en `.env` et renseigner les secrets (`SECRET_KEY`, `BACKUP_KEY`, mots de passe),
   `DEBUG=0`, `HTTPS=1`, `TRUST_PROXY=1`, `ALLOWED_HOSTS`, `CSRF_TRUSTED_ORIGINS`, un `BACKUP_DIR` sur un disque séparé.
2. `manage.py mysql_cluster setup` puis `manage.py check --deploy` (aucune alerte attendue).
3. Services :
   - **Windows** : `deploy\windows\install-services.ps1` (PowerShell administrateur) enregistre trois tâches au démarrage :
     nœuds MySQL, worker, serveur web waitress ;
   - **Linux** : `deploy/linux/*.service` (systemd).
4. Frontal TLS : `deploy/proxy/Caddyfile` (certificat automatique) ou `deploy/proxy/nginx-santeplus.conf`.

`manage.py serve --host 127.0.0.1 --port 8000 --threads 16` sert l'application (collecte des fichiers statiques,
en-têtes du proxy de confiance, worker intégré sauf `--no-worker`).

---

## 7. Commandes d'exploitation

| Commande | Rôle |
|---|---|
| `mysql_cluster setup [--reset] [--no-init]` | Crée et démarre les nœuds A, B et le bac à sable, configure la réplication GTID, initialise l'application |
| `mysql_cluster start \| stop \| status \| stop-sandbox` | Pilotage des nœuds, état des fils de réplication |
| `init_santeplus [--reset] [--no-demo]` | (Ré)initialise la base applicative et la sécurité SQL |
| `serve` | Serveur de production waitress |
| `run_worker [--once]` | Worker autonome (sauvegardes planifiées ; application du journal en mode logique) |
| `backup [--incremental] [--restore-test]` | Sauvegardes et test de restauration |
| `restore_backup <id> \| --pitr "AAAA-MM-JJ HH:MM:SS"` | Restauration complète ou à une date dans l'environnement isolé |
| `sql_security [--test] [--export fichier.sql]` | Sécurité SQL : application, tests, export |
| `verify_audit` | Vérification du chaînage du journal d'audit |
| `test apps` | 29 tests automatisés (exécutés en mode logique sur des bases de test) |

---

## 8. Sécurité SQL

`sql/securite_santeplus.sql` : vues restreintes, rôles `sp_role_*`, privilèges par table et par colonne, `REVOKE`
explicites, déclencheurs du journal d'audit. La page **Rôles & droits** exécute 20 contrôles avec des comptes MySQL
temporaires. `sql/replication_mysql_native.sql` documente la configuration GTID pour deux serveurs physiques distincts.

---

## 9. Arborescence

```
santeplus/
├── config/            paramètres (.env), URL, lanceur de tests
├── apps/
│   ├── core/          sites, référentiels, habilitations, accueil, tableau de bord, sécurité SQL, serve
│   ├── accounts/      personnel, authentification, TOTP, administration des comptes
│   ├── clinical/      patients, antécédents, consultations, examens, prescriptions, hospitalisations, soins
│   ├── billing/       prestations, factures, paiements
│   ├── audit/         journal chaîné, consultation, export, vérification
│   ├── continuity/    nœuds MySQL, réplication native et logique, bascule, sauvegardes, PITR, worker
│   └── reports/       requêtes d'exploitation
├── deploy/            proxy TLS, services Windows et systemd, modèle .env de production
├── templates/  static/  sql/
```
