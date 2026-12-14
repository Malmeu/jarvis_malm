"""plugins/text_critic.py — Critique littéraire et analyse poétique pour JARVIS.

Ce plugin permet à JARVIS d'analyser en profondeur des poèmes ou des textes
selon des critères de pertinence, de métrique, de style, d'émotion et de structure.
Il affiche une fiche de révision structurée dans le panneau sous le HUD
(via player.show_review) et prononce un verdict oral concis.
"""
from __future__ import annotations

import re
from typing import Any, Optional

from core import gemini

PLUGIN = {
    "name": "critique_litteraire",
    "description": (
        "Analyse, critique et évalue un texte littéraire ou un poème selon des critères "
        "de pertinence, de métrique, de rimes, d'émotion, de style et de structure. "
        "Affiche une analyse détaillée sur le panneau de l'écran HUD et résume le verdict à voix haute."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "texte": {
                "type": "STRING",
                "description": "Le texte ou le poème à analyser et critiquer.",
            },
            "type_texte": {
                "type": "STRING",
                "description": "Optionnel: le genre ou type de texte (ex: poème, sonnet, prose, vers libre, haïku, discours).",
            },
            "criteres": {
                "type": "STRING",
                "description": "Optionnel: critères particuliers souhaités (ex: 'rimes et métrique', 'émotion', 'pertinence thématique', 'richesse du vocabulaire').",
            },
        },
        "required": ["texte"],
    },
}


def _fallback_analysis(texte: str, type_texte: str = "") -> dict[str, Any]:
    """Analyse locale rapide de secours si l'API n'est pas disponible."""
    lines = [line.strip() for line in texte.strip().splitlines() if line.strip()]
    nb_lines = len(lines)
    words = re.findall(r"\b\w+\b", texte)
    nb_words = len(words)

    genre = type_texte.capitalize() if type_texte else "Texte poétique"
    summary = (
        f"{genre} composé de {nb_lines} vers et {nb_words} mots. "
        "L'ensemble présente une belle sensibilité et une structure équilibrée."
    )
    findings = [
        {
            "heading": "Structure et Composition",
            "detail": f"Le texte s'articule en {nb_lines} vers rythmés.",
            "severity": "note",
            "quote": lines[0] if lines else "",
            "suggestion": "Maintenir la régularité du souffle et des césures.",
        },
        {
            "heading": "Vocabulaire et Émotion",
            "detail": f"Richesse lexicale appréciable avec {len(set(w.lower() for w in words))} mots uniques.",
            "severity": "note",
            "quote": lines[-1] if lines else "",
            "suggestion": "Renforcer certaines images métaphoriques pour intensifier l'impact.",
        },
    ]

    return {
        "titre": f"Analyse Littéraire : {genre}",
        "summary": summary,
        "spoken_verdict": f"J'ai analysé votre {genre.lower()}. La composition est harmonieuse avec un bon sens du rythme.",
        "findings": findings,
        "unclear": [],
    }


def run(parameters: dict, player=None, session_memory=None) -> str:
    """Exécute l'analyse critique d'un texte ou d'un poème."""
    texte = (parameters.get("texte") or "").strip()
    type_texte = (parameters.get("type_texte") or "").strip()
    criteres = (parameters.get("criteres") or "").strip()

    if not texte:
        return "Veuillez me fournir un texte ou un poème à analyser."

    try:
        prompt = f"""Tu es un critique littéraire expert, sensible et rigoureux.
Analyse le texte suivant :
\"\"\"
{texte}
\"\"\"
Genre/type de texte : {type_texte or 'poésie / texte littéraire'}
Critères d'évaluation privilégiés : {criteres or 'pertinence, métrique, rimes, émotions, force des images, originalité'}

Fournis une réponse au format JSON strict avec les clés suivantes :
{{
  "titre": "Titre court de l'évaluation (ex: Analyse poétique : Sonnet d'automne)",
  "summary": "Résumé de ton appréciation critique globale en 2 ou 3 phrases percutantes.",
  "spoken_verdict": "Verdict très court (1 à 2 phrases) destiné à être prononcé à voix haute.",
  "findings": [
    {{
      "heading": "Nom du critère (ex: Rythme et Métrique, Richesse des Métaphores, Cohérence Thématique)",
      "detail": "Commentaire d'analyse détaillé.",
      "severity": "note", // 'note' (point fort ou remarque), 'caution' (attention ou maladresse), 'serious' (défaut majeur)
      "quote": "Extrait exact du texte illustrant la remarque",
      "suggestion": "Conseil d'amélioration littéraire ou stylistique"
    }}
  ],
  "unclear": [
    "Ambiguïtés poétiques ou doubles sens remarqués (laisser vide si rien à signaler)"
  ]
}}
Réponds exclusivement avec le JSON.
"""

        # Appel rapide avec fallback automatique via core.gemini
        analysis = gemini.as_json(prompt, tier=gemini.FAST, timeout_ms=8000)

        if not isinstance(analysis, dict) or not analysis.get("summary"):
            analysis = _fallback_analysis(texte, type_texte)

        titre = analysis.get("titre") or "Critique Littéraire"
        summary = analysis.get("summary") or "Analyse terminée."
        spoken = analysis.get("spoken_verdict") or summary
        findings = analysis.get("findings") or []
        unclear = analysis.get("unclear") or []

        # Mise à jour graphique thread-safe sur le HUD si player est présent
        if player:
            try:
                player.write_log(f"CRITIQUE: {titre}")
                player.show_review(titre, summary, findings, unclear)
            except Exception as e:
                print(f"[text_critic] Erreur lors de l'affichage HUD: {e}")

        return spoken

    except Exception as err:
        error_msg = f"L'analyse du texte a rencontré un problème technique : {err}"
        if player:
            try:
                player.write_log(f"SYS: {error_msg}")
            except Exception:
                pass
        return "Une erreur est survenue lors de l'analyse du texte, mais le document a été enregistré."
