# Mise à jour de l'ETL (rapport de test 2026-12)

Changements de cette version :

* `USER_LOGIN` Assabil envoyé comme `user_login` au backend (connexion unique par login).
* Statuts de commande : synchronisation corrigée (`sync/orders.py`, tests mis à jour).
* Nouveau `verify_update.py` : contrôle de l'installation après mise à jour (lecture seule).

## Ordre à respecter

1. **Mettre à jour le backend d'abord** (migration `014_user_login_unique`, voir
   `madec-front-et-back/MISE_A_JOUR.md`). L'ETL envoie `user_login` ; un ancien backend ne l'accepte pas.
2. Puis l'ETL, comme ci-dessous.

## Mise à jour

Docker (cas du serveur : `docker-compose.yml`, conteneur `mymadec-etl-products-1`) :

```bash
cd /root/my-madec/etl                  # dossier du déploiement
git pull origin main
docker compose up -d --build           # reconstruit l'image et relance le service
docker logs -f mymadec-etl-products-1  # attendre "Backend sync health" puis "Scheduler started"
docker exec mymadec-etl-products-1 python verify_update.py
```

Sans Docker (Windows) :

```powershell
cd C:\chemin\MADEC-ETL
git pull origin main
.\.venv\Scripts\pip install -r requirements.txt
.\.venv\Scripts\python verify_update.py --tests
# puis redémarrer le service / la tâche qui lance : python main.py
```

Le fichier `.env` n'est jamais écrasé par `git pull` (il n'est pas versionné). Aucune nouvelle variable.

## Vérification

```bash
python verify_update.py            # configuration, SQL Server, backend (lecture seule)
python verify_update.py --tests    # + tests unitaires
```

Contrôles : dépendances, `SERVICE_TOKEN`, connexion SQL Server, tables `PRODUCT / USERS / SORDER / SORDER_LINE`,
colonne `USERS.USER_LOGIN`, nombre de lignes en attente (`PROGRESSLEVEL = 0`), et acceptation du token par le backend
(`GET /sync/health`). Code de sortie `0` = tout est bon.

## Après la mise à jour

* Les statuts déjà en attente sont repris au prochain cycle (`SYNC_INTERVAL_MINUTES`, 60 min par défaut).
  Pour forcer un cycle : redémarrer le service (`RUN_ON_START=true`).
* Si des utilisateurs restent à `PROGRESSLEVEL = 10` alors que leur `user_login` n'est pas arrivé côté backend,
  les remettre à `0` dans la base intermédiaire (`UPDATE USERS SET PROGRESSLEVEL = 0 WHERE ...`) pour qu'ils soient renvoyés.

## Retour arrière

```bash
git checkout <commit précédent> && docker compose up -d --build
```
