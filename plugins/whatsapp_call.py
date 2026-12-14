"""plugins/whatsapp_call.py — Répondre, refuser et raccrocher les appels WhatsApp sur Mac.

Ce plugin permet à JARVIS de contrôler les appels WhatsApp entrants et en cours sur macOS :
- Décrocher / répondre à un appel entrant (audio ou vidéo).
- Refuser / rejeter un appel entrant.
- Raccrocher un appel en cours.
Il pilote l'application native WhatsApp et les bannières de notification macOS via AppleScript
et l'accessibilité système.
"""
from __future__ import annotations

import platform
import subprocess
import time
from typing import Any, Optional

PLUGIN = {
    "name": "gerer_appel_whatsapp",
    "description": (
        "Gère les appels téléphoniques et vidéos sur l'application WhatsApp pour Mac. "
        "Permet de décrocher (répondre) à un appel entrant, de refuser un appel, ou de raccrocher un appel en cours. "
        "À appeler lorsque l'utilisateur dit : 'réponds à l'appel WhatsApp', 'décroche WhatsApp', "
        "'prends l'appel', 'refuse l'appel', ou 'raccroche WhatsApp'."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {
                "type": "STRING",
                "description": (
                    "L'action à effectuer : 'repondre' (ou 'decrocher') pour prendre l'appel entrant, "
                    "'refuser' pour rejeter l'appel entrant, ou 'raccrocher' pour terminer l'appel en cours."
                ),
                "enum": ["repondre", "refuser", "raccrocher"],
            },
            "type_appel": {
                "type": "STRING",
                "description": "Optionnel: 'audio', 'video' ou 'auto' si l'utilisateur précise le mode de réponse.",
                "enum": ["audio", "video", "auto"],
            },
        },
        "required": ["action"],
    },
}

_APPLESCRIPT_CALL_HANDLER = """
on run {action_type, pref_mode}
    tell application "System Events"
        if not (exists process "WhatsApp") then
            return "not_running"
        end if
        
        -- 1. Vérification dans le Centre de Notifications macOS (bannière d'appel entrant)
        if exists process "NotificationCenter" then
            tell process "NotificationCenter"
                try
                    repeat with w in every window
                        repeat with b in (every button of w)
                            set bTxt to (name of b as string) & " " & (description of b as string)
                            if action_type is "repondre" then
                                if bTxt contains "Accepter" or bTxt contains "Accept" or bTxt contains "Répondre" then
                                    click b
                                    return "accepted_notification"
                                end if
                            else if action_type is "refuser" then
                                if bTxt contains "Décliner" or bTxt contains "Refuser" or bTxt contains "Decline" or bTxt contains "Rejeter" then
                                    click b
                                    return "declined_notification"
                                end if
                            end if
                        end repeat
                    end repeat
                end try
            end tell
        end if
        
        -- 2. Vérification dans l'application WhatsApp
        tell process "WhatsApp"
            set frontmost to true
            delay 0.15
            
            set callWindowFound to false
            
            repeat with w in every window
                set wTitle to (name of w as string)
                set isCallWin to false
                
                if wTitle contains "Appel" or wTitle contains "Call" or wTitle contains "entrant" or wTitle contains "incoming" then
                    set isCallWin to true
                    set callWindowFound to true
                end if
                
                -- Parcourir les boutons de la fenêtre
                try
                    repeat with b in (every button of w)
                        set bTxt to (name of b as string) & " " & (description of b as string) & " " & (title of b as string)
                        
                        if action_type is "repondre" then
                            -- Détection des boutons d'acceptation (Audio / Vidéo / Général)
                            if pref_mode is "video" and (bTxt contains "Vidéo" or bTxt contains "Video") then
                                click b
                                return "accepted_video"
                            else if pref_mode is "audio" and (bTxt contains "Audio" or bTxt contains "Voix" or bTxt contains "Voice") then
                                click b
                                return "accepted_audio"
                            else if bTxt contains "Accepter" or bTxt contains "Accept" or bTxt contains "Répondre" or bTxt contains "Décrocher" or bTxt contains "Repondre" or bTxt contains "Decrocher" then
                                click b
                                return "accepted_button"
                            end if
                            
                        else if action_type is "refuser" then
                            if bTxt contains "Décliner" or bTxt contains "Refuser" or bTxt contains "Decline" or bTxt contains "Rejeter" or bTxt contains "Decliner" then
                                click b
                                return "declined_button"
                            end if
                            
                        else if action_type is "raccrocher" then
                            if bTxt contains "Raccrocher" or bTxt contains "End" or bTxt contains "Terminer" or bTxt contains "Quitter" or bTxt contains "Leave" or bTxt contains "Fin" then
                                click b
                                return "hungup_button"
                            end if
                        end if
                    end repeat
                end try
                
                -- Vérification des boutons imbriqués dans les groupes
                try
                    repeat with g in (every group of w)
                        repeat with b in (every button of g)
                            set bTxt to (name of b as string) & " " & (description of b as string) & " " & (title of b as string)
                            if action_type is "repondre" then
                                if bTxt contains "Accepter" or bTxt contains "Accept" or bTxt contains "Répondre" or bTxt contains "Décrocher" then
                                    click b
                                    return "accepted_group_button"
                                end if
                            else if action_type is "refuser" then
                                if bTxt contains "Décliner" or bTxt contains "Refuser" or bTxt contains "Decline" then
                                    click b
                                    return "declined_group_button"
                                end if
                            else if action_type is "raccrocher" then
                                if bTxt contains "Raccrocher" or bTxt contains "End" or bTxt contains "Terminer" then
                                    click b
                                    return "hungup_group_button"
                                end if
                            end if
                        end repeat
                    end repeat
                end try
                
                -- Si une fenêtre d'appel dédiée est identifiée mais sans texte accessible sur les boutons
                if isCallWin then
                    if action_type is "repondre" then
                        key code 36 -- Touche Entrée (décrocher l'action par défaut)
                        return "accepted_callwin_enter"
                    else if action_type is "refuser" then
                        key code 53 -- Touche Échap
                        return "declined_callwin_esc"
                    else if action_type is "raccrocher" then
                        keystroke "w" using command down -- Fermer la fenêtre d'appel
                        return "hungup_cmd_w"
                    end if
                end if
            end repeat
            
            return "no_active_call"
        end tell
    end tell
end run
"""


def _execute_applescript(action: str, mode: str) -> str:
    """Exécute le script AppleScript pour contrôler l'appel WhatsApp."""
    try:
        res = subprocess.run(
            ["osascript", "-e", _APPLESCRIPT_CALL_HANDLER, action, mode],
            capture_output=True,
            text=True,
            timeout=4.0,
        )
        return res.stdout.strip()
    except subprocess.TimeoutExpired:
        return "timeout"
    except Exception as e:
        return f"error_{e}"


def run(parameters: dict, player=None, session_memory=None) -> str:
    """Point d'entrée du plugin pour JARVIS."""
    if platform.system() != "Darwin":
        return "Cette fonctionnalité est optimisée pour macOS."

    action = (parameters.get("action") or "repondre").strip().lower()
    mode = (parameters.get("type_appel") or "auto").strip().lower()

    # Normalisation des alias
    if action in ("decrocher", "repondre", "prendre", "accepter", "answer"):
        action = "repondre"
    elif action in ("refuser", "rejeter", "decliner", "decline"):
        action = "refuser"
    elif action in ("raccrocher", "terminer", "couper", "hangup"):
        action = "raccrocher"

    # Exécution du contrôle
    status = _execute_applescript(action, mode)

    if status == "not_running":
        msg = "WhatsApp n'est pas ouvert sur votre Mac. Veuillez lancer l'application."
        if player:
            player.write_log("WHATSAPP: Application non lancée")
        return msg

    if action == "repondre":
        if "accepted" in status:
            msg = "J'ai décroché votre appel WhatsApp."
            if player:
                player.write_log("WHATSAPP: Appel accepté ✓")
                player.show_content("WhatsApp", "📞 Appel WhatsApp décroché avec succès.")
            return msg
        else:
            msg = "Je n'ai pas trouvé d'appel WhatsApp entrant à décrocher en ce moment."
            if player:
                player.write_log("WHATSAPP: Aucun appel entrant détecté")
            return msg

    elif action == "refuser":
        if "declined" in status:
            msg = "L'appel WhatsApp a été refusé."
            if player:
                player.write_log("WHATSAPP: Appel refusé")
                player.show_content("WhatsApp", "🚫 Appel WhatsApp refusé.")
            return msg
        else:
            msg = "Aucun appel WhatsApp entrant à refuser."
            if player:
                player.write_log("WHATSAPP: Aucun appel à refuser")
            return msg

    elif action == "raccrocher":
        if "hungup" in status:
            msg = "L'appel WhatsApp a été raccroché."
            if player:
                player.write_log("WHATSAPP: Appel terminé")
                player.show_content("WhatsApp", "📴 Appel WhatsApp terminé.")
            return msg
        else:
            msg = "Aucun appel WhatsApp actif à raccrocher."
            if player:
                player.write_log("WHATSAPP: Aucun appel actif")
            return msg

    return "Commande WhatsApp non reconnue."
