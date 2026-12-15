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

Le `.env` n'est jamais écrasé par `git pull` (il n'est pas versionné) et aucune nouvelle variable n'est nécessaire.

Puis redémarrer le service qui lance `python main.py` (NSSM : `nssm restart <nom-du-service>`, ou tâche planifiée / terminal).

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
