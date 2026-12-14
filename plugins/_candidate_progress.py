"""plugins/_candidate_progress.py — Suivi de progression des candidates Secure Academy.

Gère exclusivement les 2 modes candidats sur Secure Academy :
- Kebiche Romaissa (`kebiche_romaissa`)
- Sahli Hanane (`sahli_hanane`)

À chaque activation :
- Crée un dossier daté sur le Bureau (via _module_transcript) avec transcription.md
  et progression_session.md.
- Charge l'historique JSON persistant dans `memory/candidates/<slug>.json`.
- Calcule l'évolution par rapport à la dernière session (delta de note, points
  acquis, axes prioritaires à travailler) pour accélérer la progression.
"""

from __future__ import annotations

import json
import threading
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

_LOCK = threading.Lock()
_ACTIVE_CANDIDATE_SLUG: str = ""

CANDIDATES: dict[str, dict[str, Any]] = {
    "kebiche_romaissa": {
        "slug": "kebiche_romaissa",
        "full_name": "Kebiche Romaissa",
        "badge": "MODE KEBICHE ROMAISSA",
        "folder_prefix": "Secure_Academy_Kebiche_Romaissa",
        "aliases": ("kebiche", "romaissa", "romaïssa", "kebiche romaissa"),
    },
    "sahli_hanane": {
        "slug": "sahli_hanane",
        "full_name": "Sahli Hanane",
        "badge": "MODE SAHLI HANANE",
        "folder_prefix": "Secure_Academy_Sahli_Hanane",
        "aliases": ("sahli", "hanane", "sahli hanane"),
    },
}


def _store_dir() -> Path:
    d = Path(__file__).resolve().parent.parent / "memory" / "candidates"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _profile_path(slug: str) -> Path:
    return _store_dir() / f"{slug}.json"


def resolve_candidate_slug(name_or_action: str) -> Optional[str]:
    """Résout un nom, prénom ou action vers 'kebiche_romaissa' ou 'sahli_hanane'."""
    low = (name_or_action or "").strip().lower()
    if not low:
        return None
    for slug, meta in CANDIDATES.items():
        if slug in low or any(alias in low for alias in meta["aliases"]):
            return slug
    return None


def set_active_candidate(slug: str) -> None:
    global _ACTIVE_CANDIDATE_SLUG
    with _LOCK:
        _ACTIVE_CANDIDATE_SLUG = slug if slug in CANDIDATES else ""


def get_active_candidate_slug() -> str:
    with _LOCK:
        return _ACTIVE_CANDIDATE_SLUG


def get_active_candidate_badge() -> str:
    slug = get_active_candidate_slug()
    if slug and slug in CANDIDATES:
        return CANDIDATES[slug]["badge"]
    return ""


def load_candidate_data(slug: str) -> dict[str, Any]:
    """Charge le profil et l'historique complet d'une candidate."""
    if slug not in CANDIDATES:
        raise ValueError(f"Candidate inconnue : {slug}")
    meta = CANDIDATES[slug]
    path = _profile_path(slug)
    with _LOCK:
        if path.is_file():
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    data.setdefault("slug", slug)
                    data.setdefault("full_name", meta["full_name"])
                    data.setdefault("sessions", [])
                    data.setdefault("evaluations", [])
                    return data
            except Exception:
                pass
        return {
            "slug": slug,
            "full_name": meta["full_name"],
            "module": "Secure Academy (COLLABL)",
            "created_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "sessions": [],
            "evaluations": [],
        }


def _save_candidate_data(slug: str, data: dict[str, Any]) -> None:
    path = _profile_path(slug)
    with _LOCK:
        path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def compute_evolution_summary(data: dict[str, Any]) -> dict[str, Any]:
    """Calcule les indicateurs d'évolution par rapport aux sessions précédentes."""
    evals: list[dict] = data.get("evaluations") or []
    sessions: list[dict] = data.get("sessions") or []

    scores = [float(e["score_20"]) for e in evals if e.get("score_20") is not None]
    last_eval = evals[-1] if evals else None
    prev_eval = evals[-2] if len(evals) >= 2 else None

    last_score = scores[-1] if scores else None
    prev_score = scores[-2] if len(scores) >= 2 else None
    best_score = max(scores) if scores else None
    avg_score = round(sum(scores) / len(scores), 1) if scores else None

    delta = round(last_score - prev_score, 1) if (last_score is not None and prev_score is not None) else None
    if delta is not None:
        trend = f"+{delta} pts" if delta > 0 else (f"{delta} pts" if delta < 0 else "stable (0 pt)")
    elif last_score is not None:
        trend = "1ère évaluation enregistrée"
    else:
        trend = "Aucune évaluation notée encore"

    weaknesses = list(last_eval.get("weaknesses") or []) if last_eval else []
    strengths = list(last_eval.get("strengths") or []) if last_eval else []
    next_focus = (last_eval.get("next_focus") or "").strip() if last_eval else ""

    return {
        "session_count": len(sessions),
        "eval_count": len(evals),
        "last_score": last_score,
        "prev_score": prev_score,
        "best_score": best_score,
        "avg_score": avg_score,
        "delta": delta,
        "trend": trend,
        "last_strengths": strengths,
        "last_weaknesses": weaknesses,
        "next_focus": next_focus,
        "last_date": last_eval.get("date", "") if last_eval else "",
    }


def activate_candidate_session(slug: str, folder_path: Path) -> tuple[dict[str, Any], dict[str, Any], str]:
    """
    Enregistre une nouvelle activation pour `slug`, écrit `progression_session.md`
    dans `folder_path`, et retourne (data, evo, hud_summary).
    """
    if slug not in CANDIDATES:
        raise ValueError(f"Candidate inconnue : {slug}")

    set_active_candidate(slug)
    data = load_candidate_data(slug)
    evo = compute_evolution_summary(data)

    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    session_num = len(data.get("sessions") or []) + 1
    data.setdefault("sessions", []).append({
        "session_num": session_num,
        "date": now_str,
        "folder": str(folder_path),
    })
    data["last_activated"] = now_str
    _save_candidate_data(slug, data)

    name = data["full_name"]
    lines = [
        f"# Suivi Secure Academy — {name}",
        f"- **Session n°** : {session_num}",
        f"- **Date** : {now_str}",
        f"- **Dossier** : `{folder_path.name}`",
        "",
        "## Évolution par rapport à la dernière session",
    ]
    if evo["eval_count"] == 0:
        lines.extend([
            "- Première session enregistrée (aucune note précédente).",
            "- Objectif du jour : maîtriser l'accroche B2C Secure Academy, la qualification (DISC 10 étapes) et la méthode Frisbee.",
        ])
    else:
        lines.extend([
            f"- **Dernière note** : {evo['last_score']}/20 ({evo['last_date']})",
            f"- **Tendance** : {evo['trend']}  |  **Meilleure note** : {evo['best_score']}/20  |  **Moyenne** : {evo['avg_score']}/20",
            f"- **Points forts acquis** : {', '.join(evo['last_strengths']) or 'Non précisés'}",
            f"- **Points faibles à corriger aujourd'hui** : {', '.join(evo['last_weaknesses']) or 'Aucun'}",
            f"- **Priorité de progression** : {evo['next_focus'] or 'Fluidité DISC & closing RDV'}",
        ])

    md_text = "\n".join(lines) + "\n"
    try:
        (folder_path / "progression_session.md").write_text(md_text, encoding="utf-8")
    except Exception as e:
        print(f"[candidate_progress] Erreur écriture progression_session.md: {e}")

    return data, evo, md_text


def record_candidate_evaluation(
    slug: str,
    score_20: float,
    strengths: list[str] | None = None,
    weaknesses: list[str] | None = None,
    next_focus: str = "",
    notes: str = "",
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Enregistre une nouvelle évaluation pour la candidate et recalcule son évolution."""
    if slug not in CANDIDATES:
        raise ValueError(f"Candidate inconnue : {slug}")

    data = load_candidate_data(slug)
    score_val = round(max(0.0, min(20.0, float(score_20))), 1)
    entry = {
        "date": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "score_20": score_val,
        "strengths": [s.strip() for s in (strengths or []) if s and s.strip()],
        "weaknesses": [w.strip() for w in (weaknesses or []) if w and w.strip()],
        "next_focus": (next_focus or "").strip(),
        "notes": (notes or "").strip(),
    }
    data.setdefault("evaluations", []).append(entry)
    _save_candidate_data(slug, data)
    evo = compute_evolution_summary(data)
    return data, evo


def format_candidate_hud(data: dict[str, Any], evo: dict[str, Any], folder_name: str = "") -> str:
    """Formate la fiche de progression pour l'écran HUD de JARVIS."""
    name = data.get("full_name", "Candidate")
    lines = [
        f"👩‍💼 MODE CANDIDATE — {name.upper()} (SECURE ACADEMY)",
        "=====================================================",
        f"📊 Session n°{evo['session_count']}  |  Évaluations : {evo['eval_count']}",
    ]
    if folder_name:
        lines.append(f"📁 Dossier Bureau : {folder_name}/")
    lines.append("")

    if evo["eval_count"] == 0:
        lines.extend([
            "🆕 PREMIÈRE SESSION :",
            "  • Aucune évaluation précédente enregistrée.",
            "  • Objectif : Trame DISC 10 étapes + Méthode Frisbee + Prise de RDV.",
        ])
    else:
        lines.extend([
            f"📈 DERNIÈRE NOTE : {evo['last_score']}/20  ({evo['trend']})",
            f"🏆 Meilleure note : {evo['best_score']}/20   |   Moyenne : {evo['avg_score']}/20",
            "",
            "✅ Points forts récents :",
            f"  {', '.join(evo['last_strengths']) or 'À confirmer'}",
            "",
            "🎯 Axes à travailler en priorité aujourd'hui :",
            f"  {', '.join(evo['last_weaknesses']) or 'Maintenir le niveau'}",
            f"  → Objectif : {evo['next_focus'] or 'Closing RDV et gestion des objections'}",
        ])

    lines.extend([
        "",
        "🗣️ COMMANDES RAPIDES :",
        f"  • « Lance une simulation d'appel pour {name} »",
        "  • « Enregistre la progression : note 14/20, ... »",
        f"  • « Bilan de progression de {name} »",
    ])
    return "\n".join(lines)
