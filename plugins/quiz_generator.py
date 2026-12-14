"""plugins/quiz_generator.py — Générateur de Quiz interactif sur le HUD de JARVIS.

Ce plugin permet à JARVIS de générer et d'afficher un quiz interactif directement
sur le panneau tactile/cliquable sous le HUD (via player.show_quiz).
L'utilisateur répond aux questions à l'écran, et à la fin, les résultats
sont automatiquement transmis à JARVIS pour qu'il donne son débriefing oral.
"""
from __future__ import annotations

import re
from typing import Any, Optional

from core import gemini

PLUGIN = {
    "name": "generer_quiz",
    "description": (
        "Génère et affiche un quiz interactif à choix multiples ou à réponse libre "
        "directement sur l'écran HUD. L'utilisateur répond sur l'interface et JARVIS "
        "analyse ensuite son score et lui fait un retour oral personnalisé."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "theme": {
                "type": "STRING",
                "description": "Le sujet ou la thématique du quiz (ex: 'Histoire de France', 'Python', 'Cinéma', 'Sciences', 'Culture générale').",
            },
            "nombre_questions": {
                "type": "INTEGER",
                "description": "Optionnel: nombre de questions souhaitées (entre 3 et 7, par défaut 4).",
            },
            "difficulte": {
                "type": "STRING",
                "description": "Optionnel: niveau de difficulté ('facile', 'moyen', 'difficile', 'expert'). Par défaut 'moyen'.",
            },
            "type_questions": {
                "type": "STRING",
                "description": "Optionnel: 'qcm' (choix multiples avec boutons cliquables) ou 'ouvert' (champ texte à saisir). Par défaut 'qcm'.",
            },
        },
        "required": ["theme"],
    },
}


def _fallback_quiz(theme: str) -> list[dict[str, Any]]:
    """Génère un quiz de secours prêt à l'emploi si l'API est indisponible."""
    return [
        {
            "question": f"Quelle est la première chose à savoir concernant : {theme} ?",
            "options": [
                "C'est un domaine riche et passionnant",
                "Cela ne présente aucun intérêt",
                "C'est totalement inconnu de l'histoire",
                "C'est apparu seulement hier",
            ],
            "answer": "C'est un domaine riche et passionnant",
            "note": f"Le sujet '{theme}' fait l'objet de nombreuses études et de culture générale.",
            "type": "qcm",
        },
        {
            "question": "Dans une démarche d'apprentissage, quelle attitude est la plus efficace ?",
            "options": [
                "La curiosité et la régularité",
                "Apprendre tout en une seule nuit",
                "Ne jamais poser de questions",
                "Abandonner dès la première erreur",
            ],
            "answer": "La curiosité et la régularité",
            "note": "La mémoire à long terme s'active par la répétition espacée et la pratique continue.",
            "type": "qcm",
        },
        {
            "question": "Qui a développé l'assistant personnel JARVIS dans la fiction Marvel ?",
            "options": ["Tony Stark", "Bruce Wayne", "Peter Parker", "Steve Rogers"],
            "answer": "Tony Stark",
            "note": "Tony Stark a créé J.A.R.V.I.S. (Just A Rather Very Intelligent System) pour gérer sa maison et ses armures.",
            "type": "qcm",
        },
    ]


def _grade_answer(question: dict, given: str) -> Optional[bool]:
    """Évalue la réponse donnée par l'utilisateur."""
    given_clean = str(given or "").strip().lower()
    expected_clean = str(question.get("answer") or "").strip().lower()
    options = [str(o).strip().lower() for o in (question.get("options") or [])]

    # Correspondance exacte
    if given_clean == expected_clean:
        return True

    # Si c'est un QCM et que la réponse sélectionnée n'est pas la bonne
    if options:
        return False

    # Question ouverte : on laisse JARVIS juger lors du debriefing
    return None


def run(parameters: dict, player=None, session_memory=None) -> str:
    """Crée les questions et monte le quiz sur l'écran HUD."""
    theme = (parameters.get("theme") or "Culture générale").strip()
    nb_q = parameters.get("nombre_questions") or 4
    try:
        nb_q = max(2, min(8, int(nb_q)))
    except (ValueError, TypeError):
        nb_q = 4

    difficulte = (parameters.get("difficulte") or "moyen").strip()
    type_q = (parameters.get("type_questions") or "qcm").strip().lower()

    is_open = type_q == "ouvert"

    try:
        if is_open:
            options_instruction = '"options": [], // Liste vide pour une réponse textuelle libre à taper'
        else:
            options_instruction = '"options": ["Option A", "Option B", "Option C", "Option D"], // Exactement 4 choix possibles dont 1 seul correct'

        prompt = f"""Tu es un maître de jeu passionnant. Génère un quiz de {nb_q} questions en français sur le thème : '{theme}'.
Difficulté demandée : {difficulte}.

Format de sortie attendu (JSON strict sous forme d'une liste d'objets) :
[
  {{
    "question": "Texte clair et précis de la question ?",
    {options_instruction},
    "answer": "La bonne réponse exacte (identique à l'une des options proposées)",
    "note": "Une brève anecdote ou explication enrichissante (1 phrase) révélée après la réponse.",
    "type": "{"ouvert" if is_open else "qcm"}"
  }}
]

Important :
- Chaque question doit être véridique et sans ambiguïté.
- Varie la position de la bonne réponse parmi les options.
- Réponds UNIQUEMENT avec la liste JSON.
"""

        questions = gemini.as_json(prompt, tier=gemini.FAST, timeout_ms=8000)

        # Validation de la structure retournée
        if not isinstance(questions, list) or len(questions) == 0:
            questions = _fallback_quiz(theme)
        else:
            validated = []
            for item in questions:
                if isinstance(item, dict) and item.get("question") and item.get("answer"):
                    opts = item.get("options") or []
                    # S'assurer que la bonne réponse est dans les options pour un QCM
                    if not is_open and opts and item["answer"] not in opts:
                        opts[0] = item["answer"]
                    item["options"] = opts
                    item["note"] = item.get("note") or ""
                    item["type"] = "ouvert" if is_open else "qcm"
                    validated.append(item)
            questions = validated if validated else _fallback_quiz(theme)

        # Affichage du quiz interactif sur l'écran HUD
        if player:
            try:
                player.show_quiz(topic=theme, questions=questions, grade=_grade_answer)
                player.write_log(f"QUIZ: Début du quiz '{theme}' ({len(questions)} questions, niveau {difficulte})")
            except Exception as e:
                print(f"[quiz_generator] Erreur lors de show_quiz: {e}")

        return (
            f"C'est parti pour le quiz sur {theme} ! J'ai affiché {len(questions)} questions "
            f"sur votre écran. Répondez quand vous voulez, je ferai le bilan à la fin."
        )

    except Exception as err:
        error_msg = f"Impossible de lancer le quiz : {err}"
        if player:
            try:
                player.write_log(f"SYS: {error_msg}")
            except Exception:
                pass
        return "Une erreur est survenue lors de la création du quiz."
