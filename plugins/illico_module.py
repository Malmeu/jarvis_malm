"""plugins/illico_module.py — Module vocal Illico Formation & Coaching Prise de RDV.

Permet d'activer directement par la voix le module Illico Formation :
- Activation du mode Illico Formation (affichage tableau de bord sur le HUD).
- Consultation du script d'appel Illico Formation (La Courneuve 93120, RDV 20 min).
- Fiches individuelles des 7 agents de la promo (Chems, Anaïs, Chafia, Roumaïssa, Hanane, Adem, Camille).
- Recherche ciblée dans la documentation Illico indexée (RAG memory/knowledge.py).
"""
from __future__ import annotations

from pathlib import Path
from typing import Optional

from core import gemini

PLUGIN = {
    "name": "module_illico",
    "description": (
        "Active et pilote le module vocal 'Illico Formation' (école de sécurité à La Courneuve 93120, "
        "prise de RDV gratuit de 20 minutes, formations SSIAP / CQP APS / TFP, et coaching de la promo "
        "de 7 agents avec la méthode ACRR). Permet aussi de lancer une 'simulation_appel' en direct "
        "où JARVIS joue un candidat à prospecter avec personnalité aléatoire. À appeler dès que l'utilisateur dit : "
        "'active le module illico', 'simulation d'appel illico', 'script d'appel illico', "
        "'fiche agent illico [nom]'. Ne PAS utiliser 'formation' pour une simulation d'appel."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {
                "type": "STRING",
                "description": (
                    "Action à effectuer : "
                    "'activer' pour activer le module Illico par la voix (défaut), "
                    "'simulation_appel' pour lancer une simulation d'appel téléphonique en direct avec personnalité aléatoire, "
                    "'script' pour afficher et rappeler le script d'appel Illico, "
                    "'agent' pour charger la fiche d'un des 7 agents (Chems, Anais, Chafia, Roumaissa, Hanane, Adem, Camille), "
                    "'recherche' pour chercher un point précis (objections ACRR, grille d'évaluation, formations) dans la doc Illico."
                ),
                "enum": ["activer", "simulation_appel", "script", "agent", "recherche"],
            },
            "candidat": {
                "type": "STRING",
                "description": "Optionnel (pour action='simulation_appel') : prénom du candidat qui prospecte.",
            },
            "langue": {
                "type": "STRING",
                "description": "Optionnel (pour action='simulation_appel') : 'fr' (défaut) ou 'en' (simulation en anglais).",
                "enum": ["fr", "en"],
            },
            "difficulte": {
                "type": "STRING",
                "description": "Optionnel (pour action='simulation_appel') : 'facile', 'normale' (défaut) ou 'difficile'.",
                "enum": ["facile", "normale", "difficile"],
            },
            "objection_ciblee": {
                "type": "STRING",
                "description": "Optionnel (pour action='simulation_appel') : objection précise à forcer pendant l'appel (ex: 'La Courneuve trop loin').",
            },
            "agent_name": {
                "type": "STRING",
                "description": "Optionnel (pour action='agent') : prénom ou nom de l'agent de la promo.",
            },
            "query": {
                "type": "STRING",
                "description": "Optionnel (pour action='recherche') : question ou mot-clé dans la documentation Illico.",
            },
        },
        "required": ["action"],
    },
}

_BASE_DIR = Path(__file__).resolve().parent.parent
_ILLICO_DIRS = [
    _BASE_DIR / "base_de_données" / "illico",
    _BASE_DIR / "documentation_illico",
]


def _find_illico_file(filename: str) -> Optional[Path]:
    for d in _ILLICO_DIRS:
        p = d / filename
        if p.exists():
            return p
    return None


def _search_illico_rag(query: str, k: int = 5) -> str:
    """Interroge la base RAG locale sur les documents Illico."""
    try:
        from memory import knowledge
        hits = knowledge.search(query, k=k)
        # Priorité aux documents illico/
        illico_hits = [h for h in hits if "illico" in h.get("path", "").lower()]
        chosen = illico_hits or hits
        if not chosen:
            return ""
        parts = []
        for h in chosen[:4]:
            heading = h.get("heading") or h.get("path", "")
            parts.append(f"[{heading}]\n{h.get('text', '').strip()}")
        return "\n\n".join(parts)
    except Exception as e:
        print(f"[illico_module] Erreur RAG: {e}")
        return ""


def _read_script_text() -> str:
    p = _find_illico_file("script_appel_illico_formation.pdf")
    if p is not None:
        try:
            from memory.knowledge import read_text
            txt = read_text(p).strip()
            if txt:
                return txt
        except Exception as e:
            print(f"[illico_module] Erreur lecture PDF script: {e}")
    return _search_illico_rag("Script d'appel Illico Formation introduction formations rendez-vous", k=5)


def _activate_in_memory() -> None:
    try:
        from memory.memory_manager import update_memory
        update_memory({
            "projects": {
                "active_module": "Illico Formation",
            },
            "notes": {
                "illico_module_status": "actif",
            },
        })
    except Exception as e:
        print(f"[illico_module] Erreur memory_manager: {e}")


def run(parameters: dict, player=None, session_memory=None) -> str:
    """Point d'entrée du plugin module_illico."""
    params = parameters or {}
    action = str(params.get("action") or "activer").strip().lower()
    candidat = str(params.get("candidat") or "").strip()
    langue = str(params.get("langue") or "fr").strip()
    difficulte = str(params.get("difficulte") or "normale").strip()
    objection_ciblee = str(params.get("objection_ciblee") or "").strip()
    agent_name = str(params.get("agent_name") or "").strip()
    query = str(params.get("query") or "").strip()

    try:
        from plugins._module_transcript import start_module_session, ensure_module_session, append_event
        if action == "simulation_appel":
            from plugins._call_simulator import build_call_simulation
            sim = build_call_simulation(
                "Illico", candidat=candidat, langue=langue,
                difficulte=difficulte, objection_ciblee=objection_ciblee,
            )
            folder = start_module_session(
                "Illico_Simulation",
                f"Simulation d'appel Illico ({sim['difficulte']}, {sim['langue']}) — Prospect: {sim['prospect_nom']} ({sim['temperament']})",
                record_audio=True,
            )
            append_event(
                f"Simulation démarrée — Candidat: {candidat or 'Non précisé'} | "
                f"Prospect: {sim['prospect_nom']} | Tempérament: {sim['temperament']} | "
                f"Difficulté: {sim['difficulte']} | Langue: {sim['langue']}"
            )
            if player:
                player.write_log(f"ILLICO SIMULATION ({sim['difficulte']}/{sim['langue']}): {sim['prospect_nom']} -> {folder.name}")
                player.show_content("Simulation d'appel — Illico", sim["hud_card"] + f"\n\n📁 Bureau : {folder.name}/")
            return sim["jarvis_prompt"]

        if action == "activer":
            _activate_in_memory()
            folder = start_module_session("Illico", "Illico Formation — La Courneuve (93120)")
            append_event("Activation du module Illico Formation")
            hud_text = (
                "🎯 MODULE ILLICO FORMATION — ACTIF\n"
                "=============================================\n\n"
                f"📁 Transcription Bureau : {folder.name}/transcription.md\n"
                "📍 École : Illico Formation — La Courneuve (93120)\n"
                "🎯 Objectif d'appel : Vendre un RDV gratuit de 20 min à l'école avec un formateur\n"
                "🛡️ Domaine : Sécurité (SSIAP, CQP APS / TFP, SST)\n"
                "🧠 Méthode objections : ACRR (Accepter, Creuser, Répondre, Reboucler)\n\n"
                "👥 PROMO DE 7 AGENTS :\n"
                "  • Rapides : Chems, Anaïs\n"
                "  • Standard : Chafia, Roumaïssa, Hanane\n"
                "  • Renforcés : Adem, Camille\n\n"
                "🗣️ COMMANDES VOCALES DISPONIBLES :\n"
                "  • « Montre le script d'appel Illico »\n"
                "  • « Charge la fiche de [Prénom] »\n"
                "  • « Comment répondre à l'objection [X] sur Illico ? »\n"
                "  • « Lance une simulation Illico avec [Prénom] »"
            )
            if player:
                player.write_log(f"ILLICO: Module activé ✓ ({folder.name})")
                player.show_content("Module Illico Formation", hud_text)

            return (
                f"Le module Illico Formation est activé et le dossier {folder.name} a été créé sur votre Bureau "
                "pour enregistrer la transcription. J'ai chargé le script d'appel de La Courneuve, "
                "la méthode ACRR et les fiches des 7 agents."
            )

        ensure_module_session("Illico", "Illico Formation — La Courneuve (93120)")
        append_event(f"Action Illico: {action} ({agent_name or query or 'général'})")

        if action == "script":
            script_txt = _read_script_text()
            if not script_txt:
                return "Je n'ai pas réussi à lire le script d'appel Illico dans la base de données."
            if player:
                player.write_log("ILLICO: Script d'appel affiché")
                player.show_content("Script d'appel — Illico Formation", script_txt[:4000])
            return (
                "J'ai affiché le script d'appel Illico Formation sur votre écran. "
                "L'objectif est de qualifier le prospect en région parisienne et de fixer un rendez-vous "
                "gratuit de 20 minutes à l'école de La Courneuve."
            )

        if action == "agent":
            target = agent_name or query or "agents"
            context = _search_illico_rag(f"fiche individuelle {target} profil support methode", k=4)
            if not context:
                return f"Je n'ai pas trouvé de fiche pour l'agent {target} dans la documentation Illico."

            # Synthèse courte pour la voix + affichage complet sur le HUD
            summary = gemini.text(
                f"En 2 phrases courtes en français, résume le profil et la priorité n°1 de l'agent '{target}' "
                f"d'après cet extrait :\n{context[:2500]}",
                tier=gemini.FAST,
                timeout_ms=6000,
            ) or f"Voici la fiche de {target} issue du guide de formation Illico."

            if player:
                player.write_log(f"ILLICO: Fiche agent {target}")
                player.show_content(f"Illico — Fiche {target}", context[:4000])
            return summary

        # action == "recherche"
        q = query or agent_name or "Illico Formation"
        context = _search_illico_rag(q, k=5)
        if not context:
            return f"Aucun passage trouvé sur '{q}' dans la documentation Illico."

        answer = gemini.text(
            f"Réponds en français de façon directe et opérationnelle (2 à 3 phrases max) à la question '{q}' "
            f"en te basant uniquement sur ces extraits de la documentation Illico Formation :\n\n{context[:3000]}",
            tier=gemini.FAST,
            timeout_ms=6000,
        ) or "Voici les passages pertinents de la documentation Illico affichés sur votre écran."

        if player:
            player.write_log(f"ILLICO: Recherche '{q[:30]}'")
            player.show_content(f"Illico — {q[:36]}", context[:4000])
        return answer

    except Exception as err:
        if player:
            try:
                player.write_log(f"SYS: module_illico erreur: {err}")
            except Exception:
                pass
        return f"Une erreur est survenue dans le module Illico : {err}"
