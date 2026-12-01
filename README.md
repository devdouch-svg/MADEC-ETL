# My Madec — Service ETL synchronisation produits

Service Python qui synchronise le catalogue produits depuis la base intermédiaire MS SQL (Assabil / MADEC) vers l’API backend My Madec.

Périmètre exclusif : **table `PRODUCT` uniquement**. Aucune synchronisation utilisateurs ni commandes.

Compatible **Windows**, **macOS** et **Linux** (exécution native ou Docker).

---

## Sommaire

1. [Architecture](#architecture)
2. [États PROGRESSLEVEL](#états-progresslevel-product)
3. [Mapping des champs](#mapping-des-champs)
4. [Endpoints backend](#endpoints-backend-utilisés)
5. [Planification](#planification)
6. [Prérequis](#prérequis)
7. [Installation ODBC](#installation-du-pilote-odbc)
8. [Variables d’environnement](#variables-denvironnement)
9. [Installation et exécution — Windows](#installation-et-exécution--windows)
10. [Installation et exécution — macOS / Linux](#installation-et-exécution--macos--linux)
11. [Docker](#docker)
12. [Structure du projet](#structure-du-projet)
13. [Comportement au démarrage](#comportement-au-démarrage)
14. [Requête SQL exécutée](#requête-sql-exécutée)
15. [Payload JSON envoyé](#payload-json-envoyé)
16. [Droits SQL recommandés](#droits-sql-recommandés)
17. [Réseau et sécurité](#réseau-et-sécurité)
18. [Journalisation](#journalisation)
19. [Exécution en arrière-plan (Windows)](#exécution-en-arrière-plan-windows)
20. [Dépannage](#dépannage)

---

## Architecture

```
┌─────────────────────────┐         ┌──────────────────────┐
│  Base intermédiaire     │         │  Backend My Madec    │
│  MS SQL Server          │  HTTP   │  /api/v1/sync/...    │
│                         │ ──────► │                      │
│  PRODUCT                │ Bearer  │  POST /products/bulk │
│  (PROGRESSLEVEL = 0)    │  token  │  GET  /health        │
└─────────────────────────┘         └──────────────────────┘
         ▲
         │ pyodbc / ODBC Driver 18
         │
┌────────┴────────┐
│  Ce service ETL │
│  (scheduler)    │
└─────────────────┘
```

### Direction du flux

| Étape | Action |
|-------|--------|
| 1 | Lecture des lignes `PRODUCT` avec `PROGRESSLEVEL = 0` |
| 2 | Transformation vers le payload JSON backend |
| 3 | `POST /sync/products/bulk` (lots de 200) |
| 4 | Mise à jour `PROGRESSLEVEL = 10` pour les codes envoyés avec succès |

Le service vide toute la file d’attente (`PROGRESSLEVEL = 0`) en boucle par lots de **200**, jusqu’à épuisement. Si un lot échoue côté API, `PROGRESSLEVEL` n’est **pas** mis à jour pour ce lot (les lignes restent à `0` et seront reprises au prochain cycle).

Timeout HTTP par requête : **60 secondes**. En cas d’erreur serveur (HTTP ≥ 500) ou d’échec réseau, nouvelles tentatives avec délais **1 s → 2 s → 4 s**.

---

## États `PROGRESSLEVEL` (PRODUCT)

| Valeur | Signification |
|--------|----------------|
| `0` | En attente d’export vers My Madec |
| `10` | Déjà synchronisé vers le backend |

Le schéma de la base intermédiaire est fourni et géré par le client (Assabil / MADEC). Ce service ne crée ni ne migre les tables : il vérifie uniquement la présence de `PRODUCT` au démarrage.

---

## Mapping des champs

| Colonne intermédiaire | Champ API backend | Notes |
|-----------------------|-------------------|--------|
| `PRODUCT_CODE` | `product_code` | Identifiant produit (clé) |
| `NAME` | `name` | Libellé |
| `DESCRIPTION` | `description` | Peut être `null` |
| `PRICE` | `base_price` | Converti en `float` ; `null` si absent |
| `DISCOUNT` | `discount_rate` | Défaut `0` |
| `HOLD` | `is_active` | Inversé : `HOLD` vrai → `is_active` faux |
| `GAMME` | `gamme` | |
| `FAMILLE` | `famille` | |
| `SOUSFAMILLE` | `sous_famille` | |
| `PRODUCTSALESGROUP_CODE` | `productsalesgroup_code` | |
| — | `unit` | Toujours `null` (absent du schéma client) |
| — | `society_code` | Toujours `null` (absent du schéma client) |
| — | `synced_from_intermediate` | Toujours `true` |

---

## Endpoints backend utilisés

Authentification : en-tête `Authorization: Bearer <SERVICE_TOKEN>`.

| Méthode | Chemin | Usage |
|---------|--------|--------|
| `GET` | `/sync/health` | Contrôle de disponibilité au démarrage |
| `POST` | `/sync/products/bulk` | Corps : `{ "items": [ ... ] }` |

`BACKEND_URL` doit pointer vers la racine API **sans** slash final obligatoire (il est normalisé), par exemple :

```text
https://api.exemple.com/api/v1
http://192.168.1.10:8000/api/v1
```

URL réelle appelée pour les produits :

```text
{BACKEND_URL}/sync/products/bulk
```

---

## Planification

| Paramètre | Défaut | Description |
|-----------|--------|-------------|
| `SYNC_INTERVAL_MINUTES` | `60` | Intervalle entre deux synchronisations (fuseau **UTC**) |
| `RUN_ON_START` | `true` | Exécute une sync immédiatement au démarrage |

Le scheduler est bloquant (`BlockingScheduler`). Le processus reste actif tant qu’il n’est pas arrêté (`Ctrl+C` ou arrêt du service / conteneur).

Valeurs booléennes acceptées dans `.env` : `true` / `false`, `1` / `0`, `yes` / `no` (insensible à la casse).

---

## Prérequis

| Élément | Détail |
|---------|--------|
| Python | **≥ 3.9** (recommandé 3.11 ou 3.12) |
| Pilote ODBC | **ODBC Driver 18 for SQL Server** |
| Réseau | Accès TCP vers MS SQL (souvent port `1433`) et vers l’API backend |
| SQL | Compte avec `SELECT` + `UPDATE` sur `PRODUCT` |
| Backend | Jeton de service ETL (`SERVICE_TOKEN`) |

---

## Installation du pilote ODBC

### Windows

1. Télécharger **Microsoft ODBC Driver 18 for SQL Server** :
   - Page officielle : [ODBC Driver for SQL Server](https://learn.microsoft.com/sql/connect/odbc/download-odbc-driver-for-sql-server)
   - Choisir l’installeur **x64** (Windows 64 bits) : `msodbcsql.msi`
2. Exécuter l’installeur (accepter la licence EULA).
3. Vérifier l’installation dans **PowerShell** :

```powershell
Get-OdbcDriver | Where-Object { $_.Name -like "*SQL Server*" } | Format-Table Name, Platform
```

Le nom attendu dans `.env` est exactement :

```text
ODBC Driver 18 for SQL Server
```

Si seul le driver 17 est disponible, renseigner :

```env
MSSQL_DRIVER=ODBC Driver 17 for SQL Server
```

### Debian / Ubuntu

```bash
curl -fsSL https://packages.microsoft.com/keys/microsoft.asc \
  | sudo gpg --dearmor -o /usr/share/keyrings/microsoft-prod.gpg
curl -fsSL https://packages.microsoft.com/config/debian/12/prod.list \
  | sudo tee /etc/apt/sources.list.d/mssql-release.list
sudo apt update
sudo ACCEPT_EULA=Y apt install -y msodbcsql18 unixodbc-dev
```

### macOS

```bash
brew tap microsoft/mssql-release https://github.com/Microsoft/homebrew-mssql-release
brew update
HOMEBREW_ACCEPT_EULA=Y brew install msodbcsql18 unixodbc
```

---

## Variables d’environnement

Fichier attendu à la racine du projet : **`.env`** (copié depuis `.env.example`).

| Variable | Obligatoire | Défaut | Description |
|----------|-------------|--------|-------------|
| `MSSQL_HOST` | oui | `localhost` | Hôte SQL Server (IP, DNS, ou nom d’instance) |
| `MSSQL_PORT` | oui | `1433` | Port TCP SQL Server |
| `MSSQL_DATABASE` | oui | `mymadec_intermediate` | Nom de la base intermédiaire |
| `MSSQL_USER` | oui | — | Utilisateur SQL (authentification SQL), compte limité, jamais `sa` |
| `MSSQL_PASSWORD` | oui | — | Mot de passe SQL |
| `MSSQL_DRIVER` | oui | `ODBC Driver 18 for SQL Server` | Nom exact du pilote ODBC. Si `SQL Server` (ancien), le TLS est désactivé (`Encrypt=no`) |
| `BACKEND_URL` | oui | `http://localhost:8000/api/v1` | Base URL de l’API (avec `/api/v1`) |
| `SERVICE_TOKEN` | oui | — | Jeton Bearer ETL |
| `ALLOW_INSECURE_HTTP` | non | `false` | Autorise `http://` vers un hôte distant (réseau privé de confiance uniquement) |
| `MSSQL_TRUST_SERVER_CERTIFICATE` | non | `false` | `true` pour un SQL Server à certificat auto-signé (réseau de confiance) |
| `SYNC_INTERVAL_MINUTES` | non | `60` | Fréquence de sync (minutes) |
| `RUN_ON_START` | non | `true` | Sync au démarrage |
| `MSSQL_DOCKER_NETWORK` | non | `madec-net` | Réseau Docker externe (compose uniquement) |

### Exemple `.env` (serveur Windows / machine locale)

```env
MSSQL_HOST=127.0.0.1
MSSQL_PORT=1433
MSSQL_DATABASE=mymadec_intermediate
MSSQL_USER=etl_products
MSSQL_PASSWORD=********
MSSQL_DRIVER=ODBC Driver 18 for SQL Server

BACKEND_URL=https://api.exemple.com/api/v1
SERVICE_TOKEN=********

SYNC_INTERVAL_MINUTES=60
RUN_ON_START=true
```

### Exemple `.env` (Docker, SQL sur le même réseau Compose)

```env
MSSQL_HOST=mssql
MSSQL_PORT=1433
MSSQL_DATABASE=mymadec_intermediate
MSSQL_USER=etl_products
MSSQL_PASSWORD=********
MSSQL_DRIVER=ODBC Driver 18 for SQL Server
# conteneur SQL à certificat auto-signé, réseau Docker privé
MSSQL_TRUST_SERVER_CERTIFICATE=true

BACKEND_URL=http://backend-api-1:8000/api/v1
# HTTP accepté ici uniquement parce que le trafic reste dans le réseau Docker
ALLOW_INSECURE_HTTP=true
SERVICE_TOKEN=********

SYNC_INTERVAL_MINUTES=60
RUN_ON_START=true
```

### Chaîne de connexion ODBC construite

Le service assemble automatiquement :

```text
DRIVER={ODBC Driver 18 for SQL Server};
SERVER=<MSSQL_HOST>,<MSSQL_PORT>;
DATABASE=<MSSQL_DATABASE>;
UID=<MSSQL_USER>;PWD=<MSSQL_PASSWORD>;
TrustServerCertificate=no;Encrypt=yes;
```

`UID` et `PWD` sont placés entre accolades. `TrustServerCertificate=yes` seulement si `MSSQL_TRUST_SERVER_CERTIFICATE=true`.

> Instance nommée SQL Server (Windows) : si vous utilisez `HOST\INSTANCE`, adapter `MSSQL_HOST` / le port selon votre configuration SQL (souvent le navigateur SQL ou un port fixe). Le format utilisé ici est `SERVER=hôte,port`.

> `BACKEND_URL` doit être en **HTTPS** pour un hôte distant : le service refuse de démarrer sinon, sauf `ALLOW_INSECURE_HTTP=true` (le jeton circule alors en clair).

---

## Installation et exécution — Windows

### 1. Installer Python (si absent)

1. Télécharger Python 3.11+ : [https://www.python.org/downloads/windows/](https://www.python.org/downloads/windows/)
2. Lancer l’installeur et **cocher** :
   - **Add python.exe to PATH**
   - (recommandé) **Install pip**
3. Ouvrir un **nouveau** PowerShell et vérifier :

```powershell
python --version
pip --version
```

Si `python` n’est pas reconnu, réinstaller en cochant « Add to PATH », ou utiliser le lanceur :

```powershell
py -3 --version
```

### 2. Installer le pilote ODBC 18

Voir [Installation du pilote ODBC → Windows](#windows).

### 3. Ouvrir le projet

```powershell
cd C:\chemin\vers\my-madec-etl-products-sync
```

### 4. Créer et activer l’environnement virtuel

**PowerShell :**

```powershell
python -m venv .venv

# Si l’activation est bloquée (politique d’exécution) :
Set-ExecutionPolicy -Scope CurrentUser RemoteSigned

.\.venv\Scripts\Activate.ps1
```

**Invite de commandes (CMD) :**

```cmd
python -m venv .venv
.venv\Scripts\activate.bat
```

Le prompt doit afficher `(.venv)` une fois activé.

### 5. Installer les dépendances

```powershell
python -m pip install --upgrade pip
pip install -r requirements.txt
```

### 6. Configurer l’environnement

```powershell
Copy-Item .env.example .env
notepad .env
```

Sous CMD :

```cmd
copy .env.example .env
notepad .env
```

Renseigner au minimum : `MSSQL_*`, `BACKEND_URL`, `SERVICE_TOKEN`.

### 7. Démarrer le service

```powershell
python main.py
```

Arrêt : `Ctrl+C`. Quitter le venv : `deactivate`.

### Vérifications rapides (Windows)

```powershell
# Pilotes ODBC installés
Get-OdbcDriver | Where-Object Name -like "*SQL*"

# Test réseau vers SQL (port 1433)
Test-NetConnection -ComputerName 127.0.0.1 -Port 1433

# Test réseau vers le backend (adapter hôte/port)
Test-NetConnection -ComputerName api.exemple.com -Port 443
```

---

## Installation et exécution — macOS / Linux

### 1. Installer Python (si absent)

**macOS**

```bash
python3 --version
# si absent :
/bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"
brew install python
```

**Ubuntu / Debian**

```bash
python3 --version
sudo apt update && sudo apt install -y python3 python3-venv python3-pip
```

### 2. Pilote ODBC

Voir [Installation du pilote ODBC](#installation-du-pilote-odbc).

### 3. Environnement virtuel et démarrage

```bash
cd my-madec-etl-products-sync

python3 -m venv .venv
source .venv/bin/activate

pip install --upgrade pip
pip install -r requirements.txt

cp .env.example .env
# Éditer .env

python main.py
```

Arrêt : `Ctrl+C`. Quitter le venv : `deactivate`.

### Dépendances Python (`requirements.txt`)

| Paquet | Rôle |
|--------|------|
| `APScheduler==3.10.4` | Planification des jobs |
| `httpx==0.27.2` | Client HTTP vers le backend |
| `pyodbc==5.1.0` | Accès MS SQL via ODBC |
| `pydantic-settings==2.6.1` | Chargement / validation de la config |
| `python-dotenv==1.0.1` | Lecture du fichier `.env` |

Sous Windows, `pyodbc` s’installe en général via une **wheel** précompilée. Si la compilation échoue, vérifier que Python est en 64 bits et que le pilote ODBC 18 x64 est installé.

---

## Docker

Utile sur Windows (Docker Desktop), macOS ou Linux. L’image embarque déjà Python 3.11 et `msodbcsql18` : **pas besoin d’installer ODBC sur l’hôte**.

### Prérequis Docker

- Docker Engine + Docker Compose v2  
- Sous Windows / macOS : [Docker Desktop](https://www.docker.com/products/docker-desktop/)
- Un réseau Docker externe nommé `madec-net` (ou valeur de `MSSQL_DOCKER_NETWORK`) auquel le conteneur SQL est déjà attaché

Créer le réseau si besoin :

```bash
docker network create madec-net
```

PowerShell (identique) :

```powershell
docker network create madec-net
```

### Build & démarrage

```bash
cp .env.example .env
# renseigner .env

docker compose up -d --build
```

Windows PowerShell :

```powershell
Copy-Item .env.example .env
# Éditer .env puis :
docker compose up -d --build
```

### Conteneur

| Élément | Valeur |
|---------|--------|
| Nom du service | `etl-products` |
| Conteneur | `mymadec-etl-products-1` |
| Image de base | `python:3.11-slim` + `msodbcsql18` |
| Redémarrage | `unless-stopped` |
| Réseau | externe `madec-net` (surchargeable via `MSSQL_DOCKER_NETWORK`) |

Dans Compose, `MSSQL_HOST` / `MSSQL_PORT` sont forcés à `mssql` / `1433` (nom DNS du conteneur SQL sur le réseau Docker). Adapter `BACKEND_URL` pour joindre l’API depuis le réseau Docker (nom de service ou IP).

### Commandes utiles

```bash
docker compose logs -f etl-products
docker compose restart etl-products
docker compose ps
docker compose down
```

---

## Structure du projet

```text
my-madec-etl-products-sync/
├── main.py                 # Point d’entrée : config, health-check, scheduler
├── config.py               # Settings (pydantic) + chaîne ODBC
├── scheduler.py            # Job intervalle produits
├── requirements.txt
├── Dockerfile
├── docker-compose.yml
├── .env.example
├── .gitignore
├── db/
│   └── intermediate.py     # Connexion MS SQL, ensure_schema, fetch/execute
└── sync/
    ├── client.py           # Client HTTP backend (health + products/bulk)
    └── products.py         # Logique ETL produits (lots de 200)
```

---

## Comportement au démarrage

1. Vérifie que `SERVICE_TOKEN` est défini (sinon code de sortie `1`)
2. Refuse de démarrer si `BACKEND_URL` est en HTTP vers un hôte non local (sauf `ALLOW_INSECURE_HTTP=true`)
3. Vérifie la présence de la table `PRODUCT` dans `MSSQL_DATABASE`
4. Appelle `GET /sync/health` sur le backend (échec → exit `1`)
5. Si `RUN_ON_START=true`, lance une synchronisation immédiate
6. Enregistre le job périodique toutes les `SYNC_INTERVAL_MINUTES` minutes (UTC)

---

## Requête SQL exécutée

Sélection (par lot) :

```sql
SELECT TOP (200)
    PRODUCT_CODE, NAME, DESCRIPTION, PRICE, DISCOUNT, HOLD,
    GAMME, FAMILLE, SOUSFAMILLE, PRODUCTSALESGROUP_CODE
FROM PRODUCT
WHERE PROGRESSLEVEL = 0
ORDER BY PRODUCT_CODE
```

Après succès API :

```sql
UPDATE PRODUCT
SET PROGRESSLEVEL = 10
WHERE PRODUCT_CODE IN (?, ?, /* ... */)
```

---

## Payload JSON envoyé

```json
{
  "items": [
    {
      "product_code": "ART001",
      "name": "Exemple",
      "description": null,
      "unit": null,
      "gamme": "...",
      "famille": "...",
      "sous_famille": "...",
      "productsalesgroup_code": "...",
      "society_code": null,
      "base_price": 12.5,
      "discount_rate": 0.0,
      "is_active": true,
      "synced_from_intermediate": true
    }
  ]
}
```

---

## Droits SQL recommandés

Limiter le compte SQL au strict nécessaire sur la base intermédiaire :

```sql
-- Créer un login / user dédié (exemple)
CREATE LOGIN etl_products WITH PASSWORD = '********';
USE mymadec_intermediate;
CREATE USER etl_products FOR LOGIN etl_products;

GRANT SELECT, UPDATE ON OBJECT::dbo.PRODUCT TO etl_products;
```

Le service n’accède qu’à `PRODUCT` (lecture des lignes en attente + mise à jour de `PROGRESSLEVEL`).

Contrôle côté données :

```sql
-- File d’attente
SELECT COUNT(*) AS pending FROM PRODUCT WHERE PROGRESSLEVEL = 0;

-- Déjà synchronisés
SELECT COUNT(*) AS done FROM PRODUCT WHERE PROGRESSLEVEL = 10;
```

---

## Réseau et sécurité

| Point | Recommandation |
|-------|----------------|
| `BACKEND_URL` | **HTTPS** obligatoire hors localhost |
| Pare-feu Windows | Autoriser sortant TCP vers le port SQL et le port API |
| SQL Server | Activer TCP/IP dans le **SQL Server Configuration Manager** ; vérifier que le port `1433` (ou custom) écoute |
| Jeton | Ne pas committer `.env` (déjà ignoré par `.gitignore`) |
| Compte SQL | Éviter `sa` en production ; utiliser un compte limité à `PRODUCT` |

---

## Journalisation

Format stdout :

```text
%(asctime)s | %(levelname)-8s | %(name)s | %(message)s
```

Loggers principaux : `etl.main`, `etl.scheduler`, `etl.products`, `etl.client`, `etl.db`.

Exemples de messages utiles :

```text
Synced batch of 200 products (total 200)
Synced 350 products to backend
No pending products (PROGRESSLEVEL=0)
Backend sync health: {...}
```

Sous Windows, pour enregistrer les logs dans un fichier :

```powershell
python main.py *> etl-products.log
```

Ou en append :

```powershell
python main.py *>> etl-products.log
```

---

## Exécution en arrière-plan (Windows)

### Option A — Fenêtre PowerShell dédiée

Lancer `python main.py` dans une session qui reste ouverte (ou une session RDP / serveur).

### Option B — Tâche planifiée Windows

1. Ouvrir **Planificateur de tâches**
2. Créer une tâche :
   - Déclencheur : *Au démarrage* (ou selon besoin)
   - Action : *Démarrer un programme*
   - Programme : `C:\chemin\vers\my-madec-etl-products-sync\.venv\Scripts\python.exe`
   - Arguments : `main.py`
   - *Démarrer dans* : `C:\chemin\vers\my-madec-etl-products-sync`
3. Cocher « Exécuter même si l’utilisateur n’est pas connecté » si applicable

Le scheduler interne gère déjà la périodicité : la tâche Windows doit surtout **garder le processus démarré** (pas besoin de relancer toutes les heures).

### Option C — Docker Desktop (Windows)

```powershell
docker compose up -d --build
```

Redémarrage automatique via `restart: unless-stopped`.

---

## Dépannage

| Symptôme | Cause probable | Action |
|----------|----------------|--------|
| `SERVICE_TOKEN is required` | `.env` manquant ou incomplet | Créer `.env` et renseigner `SERVICE_TOKEN` |
| `missing PRODUCT table` | Mauvaise base / schéma | Vérifier `MSSQL_DATABASE` et l’existence de `dbo.PRODUCT` |
| `Cannot reach backend sync API` | Réseau, URL ou token | Vérifier `BACKEND_URL`, pare-feu, jeton ; tester `/sync/health` |
| `IM002` / driver not found | Pilote ODBC absent ou mauvais nom | Installer ODBC 18 ; vérifier `MSSQL_DRIVER` avec `Get-OdbcDriver` (Windows) |
| `Login failed for user` | Identifiants SQL | Vérifier `MSSQL_USER` / `MSSQL_PASSWORD` ; auth SQL activée sur l’instance |
| `TCP Provider: Error code 0x2746` / timeout | SQL inaccessible | `Test-NetConnection` ; activer TCP/IP ; ouvrir le port |
| `python` / `pip` introuvable (Windows) | PATH | Réinstaller Python avec « Add to PATH » ou utiliser `py -3` |
| `cannot be loaded because running scripts is disabled` | Politique PowerShell | `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` |
| Échec `pip install pyodbc` (Windows) | Architecture / compilateur | Utiliser Python **64 bits** + ODBC **x64** |
| Aucun produit synchronisé | Pas de lignes `PROGRESSLEVEL = 0` | Contrôler les données côté Assabil |
| HTTP 401 / 403 | Jeton invalide | Régénérer le token ETL côté backend |
| HTTP 422 / 400 | Payload rejeté | Vérifier les valeurs `PRODUCT_CODE` / `NAME` / prix côté SQL |
| Sync partielle | Échec mid-batch | Relancer : les lignes restées à `0` seront reprises |

### Contrôle manuel côté SQL

```sql
SELECT TOP 20 PRODUCT_CODE, NAME, PRICE, HOLD, PROGRESSLEVEL
FROM PRODUCT
WHERE PROGRESSLEVEL = 0
ORDER BY PRODUCT_CODE;
```

Après une sync réussie, ces `PRODUCT_CODE` doivent passer à `PROGRESSLEVEL = 10`.
