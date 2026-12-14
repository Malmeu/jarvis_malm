"""plugins/dpc_expert.py — Expert DPC & Prospection Téléphonique (GRAAD Santé ODPC 9463).

Ce plugin intègre la base de connaissances complète de prospection DPC :
- Quotas 2026 par profession de santé (Médecins, IDEL, Kiné, Dentistes, Pharmaciens, SF).
- Guide argumentaire à froid (accroches, barrages secrétariat, arbre de découverte).
- Playbook déballe 2026 & transition vers la Certification Périodique (agencedpc.fr).
- Traitement de toutes les objections (pas le temps, qui êtes-vous, DPC va fermer...).
- Règles de conformité, termes interdits et points de décom (Welcome Call, enregistrement...).
- Scripts spécifiques suivi des indemnités / avis de paiement et classes virtuelles.

Affiche le script exact et les points clés sur le HUD, et synthétise le conseil à l'oral.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Optional

from core import gemini

PLUGIN = {
    "name": "expert_dpc_prospection",
    "description": (
        "Active le mode GRAAD (GRAAD Santé — ODPC n° 9463), lance une simulation d'appel en direct "
        "où JARVIS joue un praticien à prospecter (avec personnalité aléatoire), ou consulte la base "
        "de connaissances officielle DPC. À appeler dès que l'utilisateur dit 'active le mode graad', "
        "'simulation d'appel graad', 'fais le prospect graad', ou pose une question sur GRAAD / DPC. "
        "Ne PAS utiliser l'outil 'formation' pour une simulation d'appel : utiliser ce plugin avec action='simulation_appel'."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {
                "type": "STRING",
                "description": (
                    "Optionnel : 'consultation' (défaut) pour poser une question/objection ou activer GRAAD, "
                    "ou 'simulation_appel' pour lancer une simulation d'appel téléphonique en direct avec personnalité aléatoire."
                ),
                "enum": ["consultation", "simulation_appel"],
            },
            "question": {
                "type": "STRING",
                "description": (
                    "La question, l'objection du praticien, le script recherché, le point de conformité "
                    "ou le contexte (ex: 'activer', 'objection je n'ai pas le temps', 'quota 2026 IDEL')."
                ),
            },
            "candidat": {
                "type": "STRING",
                "description": "Optionnel (pour simulation_appel) : prénom du candidat qui prospecte.",
            },
            "langue": {
                "type": "STRING",
                "description": "Optionnel (pour simulation_appel) : 'fr' (défaut) ou 'en' (simulation en anglais).",
                "enum": ["fr", "en"],
            },
            "difficulte": {
                "type": "STRING",
                "description": "Optionnel (pour simulation_appel) : 'facile', 'normale' (défaut) ou 'difficile'.",
                "enum": ["facile", "normale", "difficile"],
            },
            "objection_ciblee": {
                "type": "STRING",
                "description": "Optionnel (pour simulation_appel) : objection précise à forcer pendant l'appel (ex: 'pas le temps', 'DPC va fermer').",
            },
            "profession": {
                "type": "STRING",
                "description": "Optionnel: profession de santé ciblée (Médecin, IDEL, Kiné, Dentiste, Pharmacien, Sage-femme).",
            },
            "contexte": {
                "type": "STRING",
                "description": "Optionnel: contexte de l'appel ('prospection à froid', 'déballe certification périodique', 'suivi indemnités', 'classe virtuelle').",
            },
        },
        "required": ["question"],
    },
}

_KB_CACHE: Optional[str] = None


def _load_knowledge_base() -> str:
    """Charge la base de connaissances depuis le fichier source ou la copie locale."""
    global _KB_CACHE
    if _KB_CACHE:
        return _KB_CACHE

    here = Path(__file__).resolve().parent
    base_dir = here.parent

    # Chemins possibles pour la base de connaissances
    candidates = [
        base_dir / "base_de_données" / "base_de_connaissances_ia_dpc_prospection (1).txt",
        base_dir / "base_de_données" / "base_de_connaissances_ia_dpc_prospection (1).txt",
        here / "_dpc_kb.txt",
    ]

    for p in candidates:
        if p.exists():
            try:
                content = p.read_text(encoding="utf-8")
                if len(content) > 1000:
                    _KB_CACHE = content
                    return _KB_CACHE
            except Exception as e:
                print(f"[dpc_expert] Erreur lecture {p}: {e}")

    # Fallback minimal si aucun fichier n'est trouvé
    _KB_CACHE = (
        "Organisme : GRAAD Santé — ODPC n° 9463 (Qualiopi).\n"
        "Quotas 2026 : Médecins (21h/an), Pharmaciens/Dentistes/SF (18h/an), IDEL/Kiné (14h/an).\n"
        "Termes interdits : Ne jamais dire 'mandaté par l'ANDPC' ou 'nous sommes l'ANDPC'. "
        "Formule autorisée : 'Mandaté par les organismes agréés par l’ANDPC'.\n"
        "Points de décom : Annonce enregistrement, clarification identité closing, Welcome call obligatoire."
    )
    return _KB_CACHE


def _local_search_fallback(question: str, kb_text: str) -> dict[str, Any]:
    """Recherche heuristique par mots-clés si le modèle LLM est indisponible."""
    q_lower = question.lower()
    titre = "Guide DPC GRAAD Santé"
    script = ""
    points = []
    conformite = ""

    if "quota" in q_lower or "heure" in q_lower:
        titre = "Quotas Annuels DPC 2026"
        script = (
            "- Médecins Généralistes & Spécialistes : 21 heures / an\n"
            "- Pharmaciens, Chirurgiens-Dentistes, Sages-femmes : 18 heures / an\n"
            "- Infirmiers Libéraux (IDEL), Kinésithérapeutes : 14 heures / an"
        )
        points = [
            "Frais pédagogiques pris en charge à 100% par l'ANDPC (0 € à avancer).",
            "Les actions DPC alimentent les blocs 1 & 2 de la Certification Périodique.",
        ]
    elif "interdit" in q_lower or "decom" in q_lower or "conformit" in q_lower:
        titre = "Règles de Conformité & Risques de Décom"
        script = (
            "1. Annonce obligatoire de l'enregistrement dès connexion au compte.\n"
            "2. Clarification d'identité au closing : 'Nous ne sommes pas l'ANDPC'.\n"
            "3. Welcome Call obligatoire (5 min, PC requis, invitation mail validée).\n"
            "4. Dates de sessions : Ne jamais inscrire 2 formations sur la même date."
        )
        points = [
            "INTERDIT : Se présenter comme l'ANDPC, l'Ordre ou une instance étatique.",
            "INTERDIT : Demander les identifiants ou mot de passe du praticien.",
            "Formule autorisée : 'Mandaté par les organismes agréés par l’ANDPC'.",
        ]
        conformite = "Vigilance absolue sur les 5 points de décom pour valider la commission."
    elif "temps" in q_lower or "occupé" in q_lower or "consultation" in q_lower:
        titre = "Traitement Objection : 'Pas le temps / En consultation'"
        script = (
            "« Je comprends tout à fait Docteur, je ne vais pas vous retenir. "
            "Ça prend littéralement 2 minutes pour faire le point. À quel moment puis-je "
            "vous rappeler : plutôt demain midi ou jeudi en fin de journée ? »"
        )
        points = [
            "Ne pas forcer si le médecin est avec un patient.",
            "Proposer un choix binaire de créneau pour verrouiller le rappel.",
        ]
    else:
        titre = "Conseil DPC & Prospection"
        script = "Consultez l'arbre de découverte ou le script de déballe 2026 pour accompagner le praticien."
        points = [
            "Organisme : GRAAD Santé (ODPC n° 9463).",
            "Objectif : Vérifier les heures disponibles et sécuriser les inscriptions.",
        ]

    return {
        "titre": titre,
        "script_recommande": script,
        "points_cles": points,
        "reponse_orale": f"Pour {question}, voici les éléments clés de la base DPC affichés sur votre écran.",
        "conformite": conformite,
    }


def run(parameters: dict, player=None, session_memory=None) -> str:
    """Traite la demande et met à jour l'interface HUD."""
    action = (parameters.get("action") or "consultation").strip().lower()
    question = (parameters.get("question") or "").strip()
    candidat = (parameters.get("candidat") or "").strip()
    langue = (parameters.get("langue") or "fr").strip()
    difficulte = (parameters.get("difficulte") or "normale").strip()
    objection_ciblee = (parameters.get("objection_ciblee") or "").strip()
    profession = (parameters.get("profession") or "").strip()
    contexte = (parameters.get("contexte") or "").strip()

    if action == "simulation_appel" or "simulation" in question.lower():
        try:
            from plugins._call_simulator import build_call_simulation
            from plugins._module_transcript import start_module_session, append_event
            sim = build_call_simulation(
                "GRAAD", candidat=candidat, langue=langue,
                difficulte=difficulte, objection_ciblee=objection_ciblee,
            )
            folder = start_module_session(
                "GRAAD_Simulation",
                f"Simulation d'appel GRAAD ({sim['difficulte']}, {sim['langue']}) — Prospect: {sim['prospect_nom']} ({sim['temperament']})",
                record_audio=True,
            )
            append_event(
                f"Simulation démarrée — Candidat: {candidat or 'Non précisé'} | "
                f"Prospect: {sim['prospect_nom']} | Tempérament: {sim['temperament']} | "
                f"Difficulté: {sim['difficulte']} | Langue: {sim['langue']}"
            )
            if player:
                player.write_log(f"GRAAD SIMULATION ({sim['difficulte']}/{sim['langue']}): {sim['prospect_nom']} -> {folder.name}")
                player.show_content("Simulation d'appel — GRAAD", sim["hud_card"] + f"\n\n📁 Bureau : {folder.name}/")
            return sim["jarvis_prompt"]
        except Exception as e:
            return f"Erreur lors du lancement de la simulation d'appel GRAAD : {e}"

    if not question:
        question = "activer le module GRAAD"

    try:
        from plugins._module_transcript import start_module_session, ensure_module_session, append_event
        q_low = question.lower()
        if any(w in q_low for w in ("activer", "active", "lance", "mode graad", "demarre")):
            folder = start_module_session("GRAAD", "GRAAD Santé — ODPC 9463 (Prospection DPC)")
            if player:
                player.write_log(f"GRAAD: Dossier créé sur le Bureau ({folder.name})")
        else:
            ensure_module_session("GRAAD", "GRAAD Santé — ODPC 9463 (Prospection DPC)")
        append_event(f"GRAAD — {question}")
    except Exception as _te:
        print(f"[dpc_expert] Erreur transcript: {_te}")

    kb_text = _load_knowledge_base()

    try:
        prompt = f"""Tu es le coach expert en prospection et réglementation DPC (Développement Professionnel Continu) pour l'organisme GRAAD Santé (ODPC n° 9463 - Qualiopi).
Tu dois répondre STRICTEMENT en t'appuyant sur cette base de connaissances :

=== BASE DE CONNAISSANCES DPC (GRAAD Santé 9463) ===
{kb_text}
=== FIN BASE DE CONNAISSANCES ===

Demande du conseiller :
- Question / Objection / Sujet : {question}
- Profession ciblée : {profession or 'Non spécifiée'}
- Contexte d'appel : {contexte or 'Général'}

Génère une réponse au format JSON strict avec la structure suivante :
{{
  "titre": "Titre clair et précis (ex: Objection : 'Pas le temps' | MG)",
  "script_recommande": "Le texte exact mot pour mot que le conseiller doit dire au téléphone (accroche, réponse d'objection ou procédure), fluide et percutant",
  "points_cles": [
    "Conseil ou règle essentielle 1",
    "Conseil ou règle essentielle 2"
  ],
  "reponse_orale": "Une synthèse courte de 1 à 2 phrases que JARVIS prononcera à voix haute pour guider le conseiller.",
  "conformite": "Alerte de conformité ou terme interdit lié au sujet (ex: 'Ne jamais dire mandaté par l'ANDPC'), ou vide si non applicable."
}}
Réponds UNIQUEMENT avec le JSON valide.
"""

        data = gemini.as_json(prompt, tier=gemini.FAST, timeout_ms=8000)

        if not isinstance(data, dict) or not data.get("script_recommande"):
            data = _local_search_fallback(question, kb_text)

        titre = data.get("titre") or "Expert DPC : GRAAD Santé"
        script = data.get("script_recommande") or ""
        points = data.get("points_cles") or []
        oral = data.get("reponse_orale") or "Voici le script recommandé pour cette situation."
        conformite = data.get("conformite") or ""

        # Affichage structuré sur le HUD via show_content
        if player:
            try:
                # Mise en forme du texte pour le panneau HUD
                hud_lines = [
                    f"🎯 {titre.upper()}",
                    "=" * 45,
                    "",
                    "📞 SCRIPT À PRONONCER :",
                    script,
                    "",
                ]

                if points:
                    hud_lines.append("📋 POINTS CLÉS & DÉMARCHE :")
                    for pt in points:
                        hud_lines.append(f"  • {pt}")
                    hud_lines.append("")

                if conformite:
                    hud_lines.append(f"⚠️ CONFORMITÉ & VIGILANCE :")
                    hud_lines.append(f"  {conformite}")
                    hud_lines.append("")

                formatted_text = "\n".join(hud_lines)

                player.write_log(f"DPC: {titre}")
                player.show_content(f"DPC: {titre[:40]}", formatted_text)

            except Exception as e:
                print(f"[dpc_expert] Erreur affichage HUD: {e}")

        return oral

    except Exception as err:
        err_msg = f"Erreur lors de la consultation DPC : {err}"
        if player:
            try:
                player.write_log(f"SYS: {err_msg}")
            except Exception:
                pass
        return "Une erreur est survenue lors de la consultation de la base DPC."
