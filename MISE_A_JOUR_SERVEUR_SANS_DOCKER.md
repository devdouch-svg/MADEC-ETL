# Mise à jour de l'ETL sur un serveur sans Docker (Windows)

À faire **après** la mise à jour du backend (`madec-front-et-back/MISE_A_JOUR_SERVEUR_SANS_DOCKER.md`, migration `014`
et suivantes) : l'ETL envoie `user_login`, qu'un ancien backend n'accepte pas.

Ce qui change dans cette version : `USER_LOGIN` envoyé au backend, synchronisation des statuts de commande corrigée,
nouveau `verify_update.py` (contrôle en lecture seule).

## 1. Mise à jour

```powershell
cd <etl>
git pull origin main
.\.venv\Scripts\pip install -r requirements.txt
.\.venv\Scripts\python verify_update.py --tests
```

Le `.env` n'est jamais écrasé par `git pull` (il n'est pas versionné) et aucune nouvelle variable n'est obligatoire, sous réserve des règles de sécurité ci-dessous.

Puis redémarrer le service qui lance `python main.py` (NSSM : `nssm restart <nom-du-service>`, ou tâche planifiée / terminal).

## Règles de sécurité de cette version (à connaître avant de redémarrer)

Cette version inclut le durcissement `security/audit-fixes`. Si le `.env` du serveur ne les respecte pas, l'ETL refuse de démarrer :

| Variable | Règle |
|----------|-------|
| `BACKEND_URL` | `https://...` obligatoire, sauf `localhost`/`127.0.0.1`. Pour un backend en `http://` sur un réseau privé de confiance, ajouter `ALLOW_INSECURE_HTTP=true` |
| `MSSQL_TRUST_SERVER_CERTIFICATE` | `false` par défaut : le certificat de SQL Server est vérifié. Pour un certificat auto-signé sur un réseau de confiance, mettre `true` |

`verify_update.py` signale ces deux cas (`BACKEND_URL accepted`, et un indice si le certificat SQL est refusé).

## 2. Ce que `verify_update.py` contrôle

Dépendances, `SERVICE_TOKEN`, connexion SQL Server, tables `PRODUCT / USERS / SORDER / SORDER_LINE`, colonne
`USERS.USER_LOGIN`, nombre de lignes en attente (`PROGRESSLEVEL = 0`) et acceptation du jeton par le backend
(`GET /sync/health`). Aucune donnée n'est lue pour être envoyée ni modifiée. Code de sortie `0` = tout est bon.

## 3. Renvoyer les utilisateurs déjà exportés (USER_LOGIN)

Les utilisateurs déjà exportés (`PROGRESSLEVEL = 10`) ne sont pas renvoyés : leur `user_login` reste vide côté backend
(la connexion par matricule ou e-mail continue de marcher). Pour les renvoyer, **en accord avec le client** puisque cela
modifie sa base intermédiaire :

```sql
UPDATE USERS SET PROGRESSLEVEL = 0 WHERE USER_LOGIN IS NOT NULL
```

Ils sont repris au prochain cycle (`SYNC_INTERVAL_MINUTES`, 60 min par défaut ; redémarrer le service pour forcer, avec
`RUN_ON_START=true`).

## Retour arrière

```powershell
git checkout <commit précédent>
```

puis redémarrer le service. Variante Docker : voir `MISE_A_JOUR.md`.
