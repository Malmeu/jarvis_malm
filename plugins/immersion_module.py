"""plugins/immersion_module.py — Mode Immersion (Visage à gauche + 2 écrans à droite).

Permet d'activer ou de quitter par la voix le Mode Immersion :
- Cache tout le reste du HUD et place le visage de JARVIS sur le côté gauche.
- Libère l'espace à droite pour deux écrans :
  1. Écran YouTube auto-piloté par JARVIS.
  2. Écran d'actualités Tech & IA en direct.
"""
from __future__ import annotations

import threading
import xml.etree.ElementTree as ET
from typing import Any

import requests

PLUGIN = {
    "name": "mode_immersion",
    "description": (
        "Active ou quitte le Mode Immersion : cache toute l'interface sauf le visage de JARVIS "
        "placé à gauche, et affiche deux grands écrans à droite (1: YouTube auto-piloté par JARVIS, "
        "2: Actualités Tech & IA en direct). Permet aussi de changer la vidéo YouTube ou d'actualiser "
        "les news Tech/IA en mode immersion. À appeler dès que l'utilisateur dit : "
        "'active le mode immersion', 'passe en mode immersion', 'quitte le mode immersion', "
        "'mets cette vidéo dans l'écran immersion', ou 'actualise les news tech'."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {
                "type": "STRING",
                "description": (
                    "'activer' pour entrer en mode immersion (défaut), "
                    "'quitter' pour revenir à l'interface normale, "
                    "'youtube' pour lancer ou changer la vidéo sur l'écran YouTube, "
                    "'actualiser_news' pour rafraîchir l'écran d'actualités Tech & IA."
                ),
                "enum": ["activer", "quitter", "youtube", "actualiser_news"],
            },
            "youtube_query": {
                "type": "STRING",
                "description": "Optionnel : sujet ou URL de la vidéo YouTube à lancer sur l'écran 1 (par défaut une vidéo IA/Tech récente).",
            },
        },
        "required": ["action"],
    },
}

_TECH_RSS_FEEDS = [
    ("Hacker News", "https://hnrss.org/frontpage?q=AI+OR+LLM+OR+OpenAI+OR+Google+OR+tech"),
    ("TechCrunch AI", "https://techcrunch.com/category/artificial-intelligence/feed/"),
    ("Numerama Tech", "https://www.numerama.com/tech/feed/"),
]


def fetch_tech_ai_news(limit: int = 10) -> list[dict[str, Any]]:
    """Récupère les dernières actualités Tech & IA depuis des flux RSS fiables."""
    items: list[dict[str, Any]] = []
    headers = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X) JARVIS/1.0"}

    for source_name, url in _TECH_RSS_FEEDS:
        try:
            r = requests.get(url, headers=headers, timeout=6.0)
            if r.status_code != 200 or not r.text.strip():
                continue
            root = ET.fromstring(r.text)
            for elem in root.findall(".//item")[:4]:
                title = (elem.findtext("title") or "").strip()
                desc = (elem.findtext("description") or "").strip()
                # Nettoyer les balises HTML basiques
                import re
                desc = re.sub(r"<[^>]+>", " ", desc)
                desc = re.sub(r"\s+", " ", desc).strip()[:140]
                if title:
                    items.append({
                        "source": source_name,
                        "title": title,
                        "summary": desc,
                    })
                if len(items) >= limit:
                    break
        except Exception as e:
            print(f"[Immersion] RSS {source_name} ignoré: {e}")
        if len(items) >= limit:
            break

    return items


def _launch_youtube_async(player, query: str) -> None:
    try:
        from actions.video_player import _resolve_youtube
        v_url, a_url, title, err = _resolve_youtube(query)
        if v_url and player and hasattr(player, "immersion_play_youtube"):
            player.immersion_play_youtube(v_url, a_url, title or query)
        elif err and player:
            player.write_log(f"IMMERSION YT: {err}")
    except Exception as e:
        print(f"[Immersion] Erreur YouTube: {e}")


def _refresh_news_async(player) -> None:
    try:
        news = fetch_tech_ai_news(limit=10)
        if player and hasattr(player, "immersion_set_news"):
            player.immersion_set_news(news)
        if player:
            player.write_log(f"IMMERSION NEWS: {len(news)} actualités Tech & IA chargées.")
    except Exception as e:
        print(f"[Immersion] Erreur news: {e}")


def run(parameters: dict, player=None, session_memory=None) -> str:
    """Point d'entrée du plugin mode_immersion."""
    params = parameters or {}
    action = str(params.get("action") or "activer").strip().lower()
    yt_query = str(params.get("youtube_query") or "").strip()

    try:
        if action == "quitter":
            if player and hasattr(player, "set_immersion"):
                player.set_immersion(False)
                player.write_log("IMMERSION: Retour au mode normal.")
            return "J'ai quitté le mode immersion et restauré l'interface complète."

        if action == "youtube":
            q = yt_query or "actualité intelligence artificielle 2026"
            if player and hasattr(player, "set_immersion"):
                player.set_immersion(True)
            threading.Thread(target=_launch_youtube_async, args=(player, q), daemon=True).start()
            return f"Je lance '{q}' sur l'écran YouTube du mode immersion."

        if action == "actualiser_news":
            threading.Thread(target=_refresh_news_async, args=(player,), daemon=True).start()
            return "J'actualise le fil d'actualités Tech et IA sur votre deuxième écran."

        # action == "activer"
        if player and hasattr(player, "set_immersion"):
            player.set_immersion(True)
            player.write_log("IMMERSION: Mode immersion activé ✓")

        q = yt_query or "intelligence artificielle actualité tech"
        threading.Thread(target=_launch_youtube_async, args=(player, q), daemon=True).start()
        threading.Thread(target=_refresh_news_async, args=(player,), daemon=True).start()

        return (
            "Mode immersion activé. Mon visage est maintenant sur la gauche avec l'écran YouTube "
            "auto-piloté et l'écran d'actualités Tech et IA à droite."
        )

    except Exception as err:
        if player:
            try:
                player.write_log(f"SYS: mode_immersion erreur: {err}")
            except Exception:
                pass
        return f"Erreur lors du basculement en mode immersion : {err}"
