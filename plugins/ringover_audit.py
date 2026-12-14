"""plugins/ringover_audit.py — Audit, appels en cours et liste des agents Ringover.

Connecté directement au serveur MCP Ringover configuré dans JARVIS :
- action='auditer'         : récupère la transcription réelle du dernier appel (via transcriptions.search)
                            et applique la grille stricte (GRAAD, Secure Academy, Illico).
- action='appels_en_cours' : liste les appels actifs en ce moment (via calls.current.list + users.list).
- action='lister_agents'   : liste les agents/utilisateurs Ringover (via users.list).
"""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

from core import gemini

PLUGIN = {
    "name": "audit_appel_ringover",
    "description": (
        "Accède directement à Ringover pour : "
        "1) auditer le dernier appel terminé et sa transcription réelle ('auditer') selon les critères "
        "stricts de GRAAD, Secure Academy ou Illico ; "
        "2) voir qui est en appel en ce moment sur Ringover ('appels_en_cours') ; "
        "3) lister les agents Ringover ('lister_agents'). "
        "À appeler dès que l'utilisateur demande : 'audite le dernier appel Ringover', "
        "'qui est en appel en ce moment sur Ringover ?', 'liste les agents Ringover', "
        "ou 'tu as accès aux agents sur Ringover ?'."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {
                "type": "STRING",
                "description": (
                    "'auditer' (défaut) pour auditer la transcription d'un appel, "
                    "'appels_en_cours' pour lister les appels actifs en direct sur Ringover, "
                    "'lister_agents' pour lister les agents/conseillers du compte Ringover."
                ),
                "enum": ["auditer", "appels_en_cours", "lister_agents"],
            },
            "module": {
                "type": "STRING",
                "description": "Le module métier de référence (pour action='auditer') : 'Illico', 'GRAAD' ou 'Secure_Academy'.",
                "enum": ["Illico", "GRAAD", "Secure_Academy"],
            },
            "agent": {
                "type": "STRING",
                "description": "Optionnel : prénom ou nom de l'agent/conseiller à filtrer.",
            },
            "transcription": {
                "type": "STRING",
                "description": "Optionnel : texte de transcription directe si fourni sans passer par l'API Ringover.",
            },
        },
        "required": ["action"],
    },
}


def _get_ringover_client():
    from plugins import connecteurs_mcp as mcp
    specs = mcp._config()
    if "ringover" not in specs:
        return None, None, (
            "Ringover n'est pas encore configuré. Ajoutez votre clé API dans "
            "⚙ → Réglages des plugins → Connecteurs MCP."
        )
    name, srv = mcp._server("ringover")
    return name, srv, ""


def _extract_transcript_text(item: dict) -> str:
    """Extrait un dialogue lisible depuis un objet transcription Ringover."""
    # Chercher les champs classiques de transcription Ringover
    for key in ("transcription_data", "speeches", "transcription", "speech_to_text", "transcript", "segments", "messages", "text", "content"):
        val = item.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
        if isinstance(val, list) and val:
            lines = []
            for seg in val:
                if isinstance(seg, dict):
                    ch = seg.get("channel_id")
                    spk = seg.get("channel") or seg.get("speaker") or seg.get("user") or (
                        f"Canal {ch}" if ch is not None else "Interlocuteur"
                    )
                    txt = seg.get("text") or seg.get("transcript") or seg.get("content") or ""
                    if txt:
                        lines.append(f"{spk}: {txt}")
                elif isinstance(seg, str):
                    lines.append(seg)
            if lines:
                return "\n".join(lines)
        if isinstance(val, dict):
            sub = _extract_transcript_text(val)
            if sub:
                return sub
    return json.dumps(item, ensure_ascii=False, indent=2)[:6000]


def _fetch_latest_ringover_transcript(agent_filter: str = "") -> tuple[Optional[str], str]:
    """Récupère la dernière transcription d'appel réelle via transcriptions.search."""
    try:
        from plugins._mcp_client import call_tool
        _, srv, err = _get_ringover_client()
        if err:
            return None, err

        ok, raw = call_tool(srv, "transcriptions.search", {"limit": 15}, timeout=20.0)
        if not ok or not raw.strip():
            return None, f"Erreur Ringover (transcriptions.search) : {raw or 'réponse vide'}"

        items = json.loads(raw)
        if isinstance(items, dict):
            items = items.get("transcriptions") or items.get("data") or items.get("list") or []
        if not isinstance(items, list) or not items:
            return None, "Aucune transcription d'appel disponible sur Ringover."

        target = None
        if agent_filter:
            af = agent_filter.lower()
            for it in items:
                if af in json.dumps(it, ensure_ascii=False).lower():
                    target = it
                    break
        if target is None:
            target = items[0]

        user_info = target.get("user") or {}
        contact_info = target.get("contact") or {}
        agent_name = user_info.get("concat_name") or user_info.get("firstname") or "Agent inconnu"
        contact_name = contact_info.get("concat_name") or target.get("from_number") or target.get("to_number") or "Contact"

        text = _extract_transcript_text(target)
        if not text.strip():
            return None, "La transcription récupérée est vide."

        header = f"Agent Ringover: {agent_name} | Contact: {contact_name} | Call ID: {target.get('call_id')}\n\n"
        return header + text, ""

    except Exception as e:
        return None, f"Erreur lors de la connexion à Ringover : {e}"


def _list_current_calls(player=None) -> str:
    """Liste les appels en cours sur Ringover en croisant avec users.list."""
    from plugins._mcp_client import call_tool
    _, srv, err = _get_ringover_client()
    if err:
        return err

    ok, raw = call_tool(srv, "calls.current.list", {}, timeout=15.0)
    if not ok:
        return f"Impossible de récupérer les appels en cours : {raw}"

    data = json.loads(raw) if raw.strip() else {}
    calls = data.get("calls") or []
    if not calls:
        if player:
            player.write_log("RINGOVER: Aucun appel en cours actuellement.")
            player.show_content("Ringover — Appels en cours", "Aucun appel actif en ce moment.")
        return "Il n'y a aucun appel en cours sur Ringover en ce moment."

    # Résoudre les user_id -> noms d'agents
    users_map: dict[int, str] = {}
    try:
        ok_u, raw_u = call_tool(srv, "users.list", {}, timeout=15.0)
        if ok_u and raw_u.strip():
            for u in (json.loads(raw_u) or []):
                uid = u.get("user_id")
                uname = u.get("concat_name") or f"{u.get('firstname', '')} {u.get('lastname', '')}".strip()
                if uid and uname:
                    users_map[int(uid)] = uname
    except Exception:
        pass

    lines = [f"📞 APPELS EN COURS SUR RINGOVER ({len(calls)})", "=" * 42, ""]
    spoken_parts = []
    for c in calls:
        uid = c.get("user_id")
        agent = users_map.get(int(uid), f"Agent #{uid}") if uid else "Agent inconnu"
        direction = "Sortant" if c.get("direction") == "OUT" else "Entrant"
        num = c.get("to_number") if c.get("direction") == "OUT" else c.get("from_number")
        status = c.get("status") or ""
        rec = "Oui" if c.get("recording") else "Non"
        lines.append(f"• {agent} — {direction} vers/de {num} | Statut : {status} | Enregistré : {rec}")
        spoken_parts.append(f"{agent} en appel {direction.lower()} ({status})")

    hud_txt = "\n".join(lines)
    if player:
        player.write_log(f"RINGOVER: {len(calls)} appel(s) en cours")
        player.show_content("Ringover — Appels en cours", hud_txt)

    return f"Il y a {len(calls)} appel(s) en cours sur Ringover : " + ", ".join(spoken_parts) + "."


def _list_agents(player=None) -> str:
    """Liste les agents/utilisateurs du compte Ringover."""
    from plugins._mcp_client import call_tool
    _, srv, err = _get_ringover_client()
    if err:
        return err

    ok, raw = call_tool(srv, "users.list", {}, timeout=15.0)
    if not ok:
        return f"Impossible de récupérer la liste des agents : {raw}"

    users = json.loads(raw) if raw.strip() else []
    if not isinstance(users, list) or not users:
        return "Aucun agent trouvé sur ce compte Ringover."

    lines = [f"👥 AGENTS RINGOVER ({len(users)})", "=" * 42, ""]
    names = []
    for u in users:
        name = (u.get("concat_name") or f"{u.get('firstname', '')} {u.get('lastname', '')}".strip() or "Sans nom").strip()
        email = u.get("email") or ""
        company = u.get("company") or ""
        lines.append(f"• {name} ({email}) — {company}")
        names.append(name)

    if player:
        player.write_log(f"RINGOVER: {len(users)} agent(s) listé(s)")
        player.show_content("Ringover — Liste des agents", "\n".join(lines)[:4000])

    preview = ", ".join(names[:8]) + ("..." if len(names) > 8 else "")
    return f"J'ai trouvé {len(users)} agents sur Ringover, notamment : {preview}."


def fetch_live_dashboard_data(include_transcriptions: bool = True) -> dict[str, Any]:
    """Récupère les appels en cours et les dernières transcriptions pour la modale Ringover."""
    from plugins._mcp_client import call_tool
    _, srv, err = _get_ringover_client()
    if err:
        return {"ok": False, "error": err, "active_calls": [], "transcriptions": []}

    users_map: dict[int, str] = {}
    try:
        ok_u, raw_u = call_tool(srv, "users.list", {}, timeout=12.0)
        if ok_u and raw_u.strip():
            for u in (json.loads(raw_u) or []):
                uid = u.get("user_id")
                uname = u.get("concat_name") or f"{u.get('firstname', '')} {u.get('lastname', '')}".strip()
                if uid and uname:
                    users_map[int(uid)] = uname
    except Exception:
        pass

    active_calls = []
    try:
        ok_c, raw_c = call_tool(srv, "calls.current.list", {}, timeout=12.0)
        if ok_c and raw_c.strip():
            for c in (json.loads(raw_c).get("calls") or []):
                uid = c.get("user_id")
                agent = users_map.get(int(uid), f"Agent #{uid}") if uid else "Agent inconnu"
                direction = "Sortant" if c.get("direction") == "OUT" else "Entrant"
                num = c.get("to_number") if c.get("direction") == "OUT" else c.get("from_number")
                active_calls.append({
                    "agent": agent,
                    "direction": direction,
                    "number": str(num or ""),
                    "status": str(c.get("status") or ""),
                    "recording": bool(c.get("recording")),
                    "created": str(c.get("creation_date") or "")[:19].replace("T", " "),
                })
    except Exception:
        pass

    transcriptions = []
    if include_transcriptions:
        try:
            ok_t, raw_t = call_tool(srv, "transcriptions.search", {"limit": 8}, timeout=18.0)
            if ok_t and raw_t.strip():
                items = json.loads(raw_t)
                if isinstance(items, dict):
                    items = items.get("transcriptions") or items.get("data") or []
                for it in (items or [])[:8]:
                    uinfo = it.get("user") or {}
                    cinfo = it.get("contact") or {}
                    td = it.get("transcription_data") or {}
                    transcriptions.append({
                        "call_id": str(it.get("call_id") or ""),
                        "agent": uinfo.get("concat_name") or uinfo.get("firstname") or "Agent",
                        "contact": cinfo.get("concat_name") or it.get("from_number") or it.get("to_number") or "Contact",
                        "date": str(it.get("creation_date") or "")[:16].replace("T", " "),
                        "duration": round(float(td.get("duration") or 0), 1),
                        "text": _extract_transcript_text(it),
                    })
        except Exception:
            pass

    return {"ok": True, "error": "", "active_calls": active_calls, "transcriptions": transcriptions}


def _audit_rules_for_module(module: str) -> str:
    m = module.lower()
    if "graad" in m:
        return (
            "Grille GRAAD Santé (ODPC 9463) :\n"
            "- Vérifier les termes interdits (DÉCOM si dit 'mandaté par l'ANDPC' ou se fait passer pour l'ANDPC/HAS/ARS).\n"
            "- Vérifier l'annonce obligatoire de l'enregistrement dès connexion au compte.\n"
            "- Vérifier la clarification d'identité au closing ('nous ne sommes pas l'ANDPC') + Welcome Call (5 min, PC, mail).\n"
            "- Vérifier la maîtrise des quotas 2026 (MG 21h, Pharm/Dent/SF 18h, IDEL/Kiné 14h).\n"
            "- Notation STRICTE sur 20 (plafond 9/20 si faute de conformité)."
        )
    if "secure" in m:
        return (
            "Grille Secure Academy × COLLABL (B2C) :\n"
            "- Respect de la trame en 10 étapes (énergie DISC adaptée).\n"
            "- Traitement des objections avec la méthode Frisbee (Recevoir -> Traiter -> Renvoyer).\n"
            "- Clarté sur le pôle (TCF/TEF/Civique, ADVF ou SSIAP 1) et RDV gratuit sans promesse d'embauche.\n"
            "- Notation STRICTE sur 20 (et équivalent /100)."
        )
    return (
        "Grille Illico Formation (La Courneuve 93120) :\n"
        "- Respect des 6 étapes de l'appel avec fluidité naturelle (pas de lecture robotique).\n"
        "- Traitement des objections avec la méthode ACRR (Accepter, Creuser, Répondre, Reboucler).\n"
        "- Vente du RDV gratuit de 20 min à l'école (SSIAP / CQP APS / TFP).\n"
        "- Notation STRICTE sur 20."
    )


def run(parameters: dict, player=None, session_memory=None) -> str:
    """Point d'entrée du plugin audit_appel_ringover."""
    params = parameters or {}
    action = str(params.get("action") or "auditer").strip().lower()
    module = str(params.get("module") or "Illico").strip()
    agent = str(params.get("agent") or "").strip()
    transcript = str(params.get("transcription") or "").strip()

    try:
        if action == "appels_en_cours":
            return _list_current_calls(player=player)

        if action == "lister_agents":
            return _list_agents(player=player)

        if not transcript:
            fetched, err_msg = _fetch_latest_ringover_transcript(agent_filter=agent)
            if not fetched:
                if player:
                    player.write_log(f"AUDIT RINGOVER: {err_msg}")
                    player.show_content("Audit Ringover — Information", err_msg)
                return err_msg
            transcript = fetched

        rules = _audit_rules_for_module(module)
        prompt = (
            f"Tu es auditeur qualité strict pour {module}.\n"
            f"{rules}\n\n"
            f"Agent audité : {agent or 'Voir en-tête transcription'}\n"
            f"Données / Transcription de l'appel :\n\"\"\"\n{transcript[:8000]}\n\"\"\"\n\n"
            "Réponds EXCLUSIVEMENT en JSON strict :\n"
            "{\n"
            '  "note": "Note stricte sur 20 (ex: 11/20)",\n'
            '  "resume": "Synthèse critique de l\'appel en 2 phrases",\n'
            '  "conformite": "OK ou ALERTE avec le détail précis",\n'
            '  "points_forts": ["Point fort 1"],\n'
            '  "erreurs_penalites": ["Erreur précise et points retirés"],\n'
            '  "plan_action": "1 à 2 axes d\'amélioration concrets",\n'
            '  "verdict_oral": "Verdict court (2 phrases) à prononcer à voix haute"\n'
            "}"
        )

        audit = gemini.as_json(prompt, tier=gemini.FAST, timeout_ms=15000)
        if not isinstance(audit, dict) or not audit.get("note"):
            return "L'analyse IA de l'appel n'a pas abouti. Réessayez dans un instant."

        now = datetime.now()
        desktop = Path.home() / "Desktop"
        desktop.mkdir(parents=True, exist_ok=True)
        out_dir = desktop / f"Audit_Ringover_{module}_{now.strftime('%Y-%m-%d_%Hh%M')}"
        out_dir.mkdir(parents=True, exist_ok=True)

        report_lines = [
            f"# Audit Qualité Ringover — {module}",
            f"- **Date** : {now.strftime('%d/%m/%Y %H:%M')}",
            f"- **Agent** : {agent or 'Extrait Ringover'}",
            f"- **Note** : **{audit.get('note')}**",
            f"- **Conformité** : {audit.get('conformite')}",
            "",
            "## Synthèse",
            str(audit.get("resume") or ""),
            "",
            "## Points forts",
            *[f"- {p}" for p in (audit.get("points_forts") or [])],
            "",
            "## Erreurs & Pénalités",
            *[f"- {e}" for e in (audit.get("erreurs_penalites") or [])],
            "",
            "## Plan d'action",
            str(audit.get("plan_action") or ""),
        ]
        (out_dir / "audit_appel.md").write_text("\n".join(report_lines), encoding="utf-8")

        hud_text = "\n".join(report_lines)
        if player:
            player.write_log(f"AUDIT RINGOVER ({module}): {audit.get('note')} -> {out_dir.name}")
            player.show_content(f"Audit Ringover — {module} ({audit.get('note')})", hud_text[:4000])

        return str(audit.get("verdict_oral") or f"Audit terminé avec la note de {audit.get('note')}.")

    except Exception as err:
        if player:
            try:
                player.write_log(f"SYS: audit_appel_ringover erreur: {err}")
            except Exception:
                pass
        return f"Erreur lors de la requête Ringover : {err}"
