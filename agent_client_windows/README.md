# Client Audio JARVIS — Poste Agent Windows

Ce dossier permet à un poste Windows (téléconseiller) d'envoyer en temps réel l'audio de son appel (**son micro + le son de son casque Ringover**) vers votre Mac exécutant JARVIS.

## Installation sur un PC Windows (1 minute)

1. Copiez ce dossier `agent_client_windows` sur le PC Windows de l'agent.
2. Double-cliquez sur **`install_et_lancer.bat`**.
3. Au premier lancement, renseignez :
   - Le prénom de l'agent (ex. `Marie`, `Mina`, `Nélya`, `Sofia`).
   - L'adresse IP du Mac JARVIS sur le réseau local (ex. `192.168.100.146`).
   - Le port du serveur Dashboard affiché au lancement de JARVIS (ex. `8002` ou `8000`).
4. Ces informations sont enregistrées dans `config.ini` pour les lancements suivants.

## Côté Mac (dans JARVIS)

Ouvrez **`📞 RINGOVER LIVE`** dans le HUD de JARVIS :
- Le poste de l'agent apparaît dans le sélecteur **« Écoute audio temps réel »**.
- Cliquez sur **`🎧 ÉCOUTER EN DIRECT`** pour entendre l'appel dans votre casque/haut-parleur et voir la transcription s'afficher en direct.
