SOULLESS — DEPLOIEMENT RAILWAY

FICHIERS INCLUS
- main.py : bot + dashboard web
- data.json : données initiales (copiées une seule fois dans le volume au premier démarrage)
- requirements.txt : dépendances Python
- Dockerfile : image de déploiement

IMPORTANT — SECRETS
Ne téléversez jamais token.txt, oauth.json, oauth_tokens.json ou dashboard_password.txt dans GitHub.
Les anciens secrets transmis précédemment doivent être renouvelés avant la mise en ligne.

CONFIGURATION RAILWAY
1. Créez un projet Railway et un service depuis ce dossier ou un dépôt GitHub privé.
2. Ajoutez un Volume au service, avec le chemin de montage : /data
3. Dans Variables, ajoutez :
   DATA_DIR=/data
   DISCORD_TOKEN=<NOUVEAU_TOKEN_DU_BOT>
   DASHBOARD_PASSWORD=<NOUVEAU_MOT_DE_PASSE_LONG_ET_UNIQUE>
   OAUTH_CLIENT_ID=<CLIENT_ID_DISCORD>
   OAUTH_CLIENT_SECRET=<NOUVEAU_CLIENT_SECRET_OAUTH>
   OAUTH_REDIRECT_URI=https://VOTRE-DOMAINE-RAILWAY/callback
   PUBLIC_BASE_URL=https://VOTRE-DOMAINE-RAILWAY
4. Dans Discord Developer Portal > OAuth2 > Redirects, ajoutez exactement la même valeur que OAUTH_REDIRECT_URI.
5. Dans Railway, générez un domaine public pour le service.
6. Remplacez VOTRE-DOMAINE-RAILWAY dans OAUTH_REDIRECT_URI et PUBLIC_BASE_URL par ce domaine réel.
7. Déployez. Le serveur écoute automatiquement sur le port Railway (PORT) et sur 0.0.0.0.

INTENTS DISCORD
Dans Discord Developer Portal > Bot, activez les intents requis par le code :
- Server Members Intent
- Message Content Intent
- Presence Intent seulement si votre configuration l'utilise

PERSISTANCE
Le volume /data conserve data.json, oauth_tokens.json et dashboard_password.txt entre les déploiements.
Ne retirez pas le volume. Faites une sauvegarde avant toute modification majeure.

DASHBOARD
Après le déploiement, ouvrez : https://VOTRE-DOMAINE-RAILWAY/dashboard
Le mot de passe est celui de DASHBOARD_PASSWORD.
La commande +panel peut aussi afficher le lien du panel une fois PUBLIC_BASE_URL configuré.

OAUTH
Si vous n'utilisez pas les fonctions d'autorisation de membres (+verifpanel / +everyonejoin), laissez les variables OAuth vides et ne configurez pas le redirect URI. Le dashboard par mot de passe reste disponible.
