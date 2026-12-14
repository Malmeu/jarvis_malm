"""
Plugin JARVIS : Réseau Local & Périphériques (LAN).

Permet à JARVIS de :
1. Scanner le réseau local (appareils, IP, MAC, fabricants, ports/services, mDNS, nouveaux appareils).
2. Piloter des PC / Mac sur le réseau (ping, Wake-on-LAN, commandes SSH, registre d'alias).
3. Piloter des équipements & domotique locale (imprimantes réseau, Home Assistant, MQTT, Tuya).
"""

from __future__ import annotations

import threading

from plugins import _network_lan as lan

PLUGIN = {
    "name": "reseau_local",
    "description": (
        "Explore et pilote les périphériques du réseau local (LAN/Wi-Fi). "
        "Utilise cet outil quand l'utilisateur demande de : vérifier ou connecter le Wi-Fi, "
        "générer une carte / map / mapping visuel des PC et appareils du réseau, "
        "scanner le réseau, voir qui est connecté au Wi-Fi, "
        "vérifier si un appareil/PC répond (ping), voir les ports ouverts, allumer un PC à distance (Wake-on-LAN), "
        "exécuter une commande SSH sur un autre poste, enregistrer un appareil réseau avec un alias, "
        "lister les imprimantes réseau, lancer une impression ou une page de test d'impression, "
        "ou piloter la domotique locale (Home Assistant, MQTT, Tuya / Smart Life)."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {
                "type": "STRING",
                "description": (
                    "Action à effectuer : "
                    "'wifi' (voir le statut Wi-Fi actuel ou se connecter à un réseau Wi-Fi), "
                    "'map' ou 'mapping' (afficher la carte 3D transparente des PC et caméras sur le HUD à la place de JARVIS), "
                    "'fermer_map' (revenir à l'affichage de JARVIS sur le HUD), "
                    "'scan' (scanner tout le réseau local), "
                    "'ping' (tester la connexion d'un appareil), "
                    "'ports' (scanner les services/ports ouverts sur une cible), "
                    "'wol' (allumer un PC via Wake-on-LAN), "
                    "'ssh' (exécuter une commande SSH sur un poste distant), "
                    "'enregistrer' (sauvegarder un alias pour un appareil), "
                    "'appareils' (lister les appareils enregistrés), "
                    "'imprimantes' (lister les imprimantes réseau), "
                    "'imprimer' ou 'test_impression' (imprimer un fichier, un texte ou une page de test), "
                    "'domotique' (piloter Home Assistant, MQTT ou Tuya, ou configurer leurs accès)."
                ),
            },
            "cible": {
                "type": "STRING",
                "description": "IP, nom d'hôte, adresse MAC ou alias enregistré (ex: '192.168.1.25', 'pc_marie', 'AA:BB:CC:DD:EE:FF').",
            },
            "commande": {
                "type": "STRING",
                "description": "Commande à exécuter en SSH, ou action domotique ('on', 'off', 'toggle', 'status', 'states', 'mqtt_pub', 'config').",
            },
            "alias": {
                "type": "STRING",
                "description": "Nom court à enregistrer pour un appareil (ex: 'pc_marie', 'serveur').",
            },
            "mac": {
                "type": "STRING",
                "description": "Adresse MAC optionnelle pour 'enregistrer' ou 'wol'.",
            },
            "utilisateur": {
                "type": "STRING",
                "description": "Nom d'utilisateur SSH optionnel.",
            },
            "protocole": {
                "type": "STRING",
                "description": "Pour 'domotique' : 'ha' (Home Assistant), 'mqtt', ou 'tuya'.",
            },
            "entite": {
                "type": "STRING",
                "description": "Pour domotique : entity_id Home Assistant (ex: 'light.salon'), topic MQTT, ou device_id Tuya.",
            },
            "valeur": {
                "type": "STRING",
                "description": "Pour MQTT : payload à publier ; pour Tuya : local_key ; pour config domotique : URL/broker/token JSON.",
            },
        },
        "required": ["action"],
    },
}


def _log(player, msg: str) -> None:
    if player:
        try:
            player.write_log(msg)
        except Exception:
            pass


def _show(player, title: str, content: str) -> None:
    if player:
        try:
            player.show_content(title, content)
        except Exception:
            pass


def _run_scan_bg(player) -> None:
    try:
        res = lan.scan_network(probe_ports=True)
        report = lan.format_scan_report(res)
        _show(player, f"RÉSEAU LOCAL ({res['subnet']})", report)
        n = len(res["devices"])
        new_n = len(res.get("new_devices", []))
        summary = f"Scan réseau terminé : {n} appareil(s) détecté(s)"
        if new_n:
            summary += f", dont {new_n} nouveau(x)"
        _log(player, f"RÉSEAU: {summary}.")
    except Exception as e:
        _log(player, f"RÉSEAU erreur scan: {e}")


def _run_map_bg(player) -> None:
    try:
        html_path, scan, wifi = lan.generate_network_map_html(open_browser=False)
        if player is not None and hasattr(player, "show_network_map"):
            try:
                player.show_network_map({"scan": scan, "wifi": wifi})
            except Exception:
                pass
        else:
            ascii_map = lan.build_ascii_map(scan, wifi)
            _show(player, f"CARTE RÉSEAU ({wifi.get('ssid', 'LAN')})", f"{ascii_map}\n\nCarte HTML : {html_path}")
        _log(player, f"RÉSEAU: Map 3D affichée sur le HUD ({len(scan.get('devices', []))} appareil(s)).")
    except Exception as e:
        _log(player, f"RÉSEAU erreur map: {e}")


def _run_ports_bg(player, target: str) -> None:
    try:
        ip, _, _ = lan._resolve_target(target)
        host = ip or target
        ports = lan.check_ports(host)
        if ports:
            lines = [f"• Port {p} — {lbl}" for p, lbl in ports]
            body = f"Hôte : {host}\n\nServices ouverts :\n" + "\n".join(lines)
            _log(player, f"RÉSEAU: {len(ports)} port(s) ouvert(s) sur {host}.")
        else:
            body = f"Hôte : {host}\n\nAucun port courant ouvert détecté."
            _log(player, f"RÉSEAU: Aucun port courant ouvert sur {host}.")
        _show(player, f"PORTS RÉSEAU — {host}", body)
    except Exception as e:
        _log(player, f"RÉSEAU erreur ports: {e}")


def _run_ssh_bg(player, target: str, command: str, user: str) -> None:
    try:
        ok, out = lan.ssh_command(target, command, user=user)
        status = "OK" if ok else "ÉCHEC"
        _show(player, f"SSH ({status}) — {target}", f"$ {command}\n\n{out}")
        _log(player, f"SSH {target} ({status}): {out[:140]}")
    except Exception as e:
        _log(player, f"SSH erreur: {e}")


def run(parameters: dict, player=None, session_memory=None) -> str:
    try:
        action = (parameters.get("action") or "").strip().lower()
        cible = (parameters.get("cible") or "").strip()
        commande = (parameters.get("commande") or "").strip()
        alias = (parameters.get("alias") or "").strip()
        mac = (parameters.get("mac") or "").strip()
        utilisateur = (parameters.get("utilisateur") or "").strip()
        protocole = (parameters.get("protocole") or "").strip().lower()
        entite = (parameters.get("entite") or "").strip()
        valeur = (parameters.get("valeur") or "").strip()

        if action in ("wifi", "wi-fi"):
            if cible and commande in ("connect", "connecter", "connexion", "") and (valeur or commande in ("connect", "connecter", "connexion")):
                ok, msg = lan.connect_wifi(ssid=cible, password=valeur)
                _log(player, f"WI-FI: {msg}")
                return msg
            st = lan.get_wifi_status()
            txt = (
                f"Wi-Fi : {'Connecté' if st['connected'] else 'Déconnecté'}\n"
                f"Réseau (SSID) : {st['ssid']}\n"
                f"Interface : {st['interface']} (alimentation : {st['power']})\n"
                f"IP locale : {st['local_ip']}\n"
                f"Sous-réseau : {st['subnet']}\n"
                f"Passerelle / Routeur : {st['gateway'] or 'N/A'}"
            )
            _show(player, "STATUT WI-FI JARVIS", txt)
            _log(player, f"WI-FI: {st['ssid']} ({st['local_ip']})")
            if st["connected"]:
                return f"Sir, JARVIS est connecté au Wi-Fi {st['ssid']} avec l'adresse IP {st['local_ip']}."
            return "Sir, le Mac ne semble pas connecté à un réseau Wi-Fi actif."

        if action in ("map", "mapping", "carte", "cartographie", "topologie"):
            local_ip, subnet = lan.get_local_ip_and_subnet()
            _log(player, f"RÉSEAU: Génération de la map 3D sur le HUD ({subnet})...")
            threading.Thread(target=_run_map_bg, args=(player,), daemon=True).start()
            return f"Sir, je scanne le réseau {subnet} et j'affiche la carte 3D directement sur le HUD à ma place."

        if action in ("fermer_map", "retour_jarvis", "close_map", "hide_map"):
            if player is not None and hasattr(player, "hide_network_map"):
                player.hide_network_map()
            return "Sir, je réaffiche mon interface principale sur le HUD."

        if action in ("scan", "scanner", "decouvrir", "découvrir"):
            local_ip, subnet = lan.get_local_ip_and_subnet()
            _log(player, f"RÉSEAU: Scan du sous-réseau {subnet} en cours...")
            threading.Thread(target=_run_scan_bg, args=(player,), daemon=True).start()
            return f"Sir, je lance le scan complet du réseau local {subnet} depuis {local_ip}. Les résultats s'afficheront sur le HUD dans quelques secondes."

        if action == "ping":
            if not cible:
                return "Sir, indiquez l'adresse IP ou le nom de l'appareil à tester."
            ip, _, _ = lan._resolve_target(cible)
            host = ip or cible
            ok, rtt = lan.ping_host(host, timeout_ms=800)
            if ok:
                msg = f"L'appareil {host} est en ligne (latence {rtt} ms)."
            else:
                msg = f"L'appareil {host} ne répond pas au ping."
            _log(player, f"RÉSEAU: {msg}")
            return msg

        if action in ("ports", "services"):
            if not cible:
                return "Sir, indiquez l'adresse IP ou le nom de l'appareil à inspecter."
            _log(player, f"RÉSEAU: Analyse des ports sur {cible}...")
            threading.Thread(target=_run_ports_bg, args=(player, cible), daemon=True).start()
            return f"Sir, j'analyse les services ouverts sur {cible}. Le détail va s'afficher sur le HUD."

        if action in ("wol", "wake", "allumer"):
            if not cible and not mac:
                return "Sir, indiquez le nom, l'IP ou l'adresse MAC du poste à allumer."
            ok, msg = lan.wake_on_lan(mac or cible)
            _log(player, f"RÉSEAU WoL: {msg}")
            return msg

        if action == "ssh":
            if not cible or not commande:
                return "Sir, il me faut la cible et la commande SSH à exécuter."
            _log(player, f"SSH: Exécution sur {cible}...")
            threading.Thread(target=_run_ssh_bg, args=(player, cible, commande, utilisateur), daemon=True).start()
            return f"Sir, j'exécute la commande SSH sur {cible}. La sortie s'affichera sur le HUD."

        if action in ("enregistrer", "sauvegarder", "register"):
            name = alias or cible
            if not name:
                return "Sir, donnez un alias pour enregistrer cet appareil."
            ip_arg = cible if (alias and cible) else ""
            entry = lan.register_device(alias=name, ip=ip_arg, mac=mac, ssh_user=utilisateur)
            msg = f"Appareil '{name}' enregistré : {entry}"
            _log(player, f"RÉSEAU: {msg}")
            return f"Sir, l'appareil {name} est enregistré dans votre réseau local."

        if action in ("appareils", "liste", "list"):
            saved = lan.list_saved_devices()
            if not saved:
                return "Aucun appareil n'est encore enregistré sous un alias. Lancez un scan réseau ou enregistrez un appareil."
            lines = []
            for k, v in saved.items():
                lines.append(f"• {k} — IP: {v.get('ip', '?')}  |  MAC: {v.get('mac', '?')}  |  SSH: {v.get('ssh_user', '-')}")
            _show(player, "APPAREILS RÉSEAU ENREGISTRÉS", "\n".join(lines))
            return f"Sir, vous avez {len(saved)} appareil(s) enregistré(s). La liste est affichée sur le HUD."

        if action in ("imprimantes", "imprimante", "printer", "printers"):
            out = lan.get_printers()
            _show(player, "IMPRIMANTES RÉSEAU", out)
            _log(player, "RÉSEAU: Liste des imprimantes affichée.")
            return "Sir, j'ai affiché l'état des imprimantes réseau sur le HUD."

        if action in ("imprimer", "test_impression", "print", "print_test"):
            is_test = action in ("test_impression", "print_test") or commande.lower() in ("test", "page_test", "test_page")
            file_arg = "" if is_test else (commande if commande else "")
            ok, msg = lan.print_document(
                printer=cible,
                file_path=file_arg,
                text=valeur,
                test_page=is_test or (not file_arg and not valeur),
            )
            _log(player, f"IMPRESSION: {msg}")
            if ok:
                _show(player, "IMPRESSION LANCÉE", msg)
            return msg

        if action in ("domotique", "iot", "home_assistant", "mqtt", "tuya"):
            if commande == "config":
                import json
                try:
                    data = json.loads(valeur) if valeur else {}
                except Exception:
                    data = {}
                lan.configure_iot(
                    ha_url=data.get("ha_url", ""),
                    ha_token=data.get("ha_token", ""),
                    mqtt_broker=data.get("mqtt_broker", ""),
                    mqtt_port=data.get("mqtt_port", 1883),
                    mqtt_user=data.get("mqtt_user", ""),
                    mqtt_password=data.get("mqtt_password", ""),
                )
                return "Configuration domotique locale mise à jour."

            if protocole in ("ha", "home_assistant", "homeassistant") or (not protocole and "." in entite):
                ok, res = lan.home_assistant_call(entity_id=entite, service=commande or "toggle")
                if ok and "\n" in res:
                    _show(player, "HOME ASSISTANT — ÉTATS", res)
                    return "Sir, j'ai affiché les entités Home Assistant sur le HUD."
                _log(player, f"DOMOTIQUE HA: {res}")
                return res

            if protocole == "mqtt":
                if not entite:
                    return "Sir, indiquez le topic MQTT dans 'entite'."
                ok, res = lan.mqtt_publish(topic=entite, payload=valeur or commande, broker=cible)
                _log(player, f"DOMOTIQUE MQTT: {res}")
                return res

            if protocole == "tuya":
                ok, res = lan.tuya_control(device_id=entite, ip=cible, local_key=valeur, action=commande or "status")
                _log(player, f"DOMOTIQUE TUYA: {res}")
                return res

            return "Sir, précisez le protocole domotique ('ha', 'mqtt' ou 'tuya') et l'entité à piloter."

        return (
            f"Action réseau inconnue : '{action}'. "
            "Actions disponibles : wifi, map, fermer_map, scan, ping, ports, wol, ssh, enregistrer, appareils, imprimantes, imprimer, test_impression, domotique."
        )
    except Exception as e:
        return f"Sir, erreur du module réseau local : {e}"
