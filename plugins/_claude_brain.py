"""
Le cerveau du mode Claude : Claude Opus 5.5 avec recherche web, mémoire de
JARVIS, Chrome invisible et une partie des outils de l'ordinateur.

QUI FAIT QUOI
    Gemini Live garde la voix (écoute, parole, avatar). Quand le mode Claude
    est actif, Gemini confie toute demande qui demande de la réflexion à
    l'outil `mode_claude`, qui appelle `ask()` ici dans un thread à part, puis
    renvoie la réponse dans la conversation pour que Gemini la dise.

    Les requêtes de fond du reste de l'application (core.gemini : quiz,
    plugins DPC, tâches de fond, résumés…) passent aussi par Claude en premier
    tant que le mode est actif : `set_active()` règle `sidecar_first`.

L'API
    SDK officiel `anthropic`, client construit avec la clé déjà enregistrée
    dans ⚙ → ENGINE & PROVIDERS (provider « anthropic »). Réflexion adaptative
    (toujours active sur Opus 5.5), effort choisi selon la profondeur demandée,
    streaming + get_final_message() pour ne jamais buter sur un délai HTTP.
    Outils serveur web_search / web_fetch (exécutés chez Anthropic), plus des
    outils exécutés ici : mémoire, Chrome invisible, outils JARVIS.
    Repli côté serveur (`fallbacks: "default"`) quand un classifieur refuse.
"""
from __future__ import annotations

import json
import re
import threading
import time
from pathlib import Path

_BASE = Path(__file__).resolve().parent.parent
MODEL = "claude-opus-5-5"
NS = "mode_claude"
PROVIDER_ID = "anthropic"

EFFORT = {"rapide": "low", "normale": "medium", "approfondie": "high"}
_MAX_ROUNDS = 16
_DEADLINE_S = 8 * 60
_HISTORY_KEEP = 6

# Les outils de l'application que Claude peut utiliser lui-même. Choisis pour
# être utiles et sans conséquence hors de la machine : rien qui envoie un
# message (send_message), pilote la souris et le clavier (computer_control),
# exécute du code (code_helper, dev_agent) ou installe quelque chose.
JARVIS_TOOLS = (
    "open_app", "computer_settings", "file_controller", "desktop_control",
    "document_viewer", "reminder", "weather_report", "youtube_video",
    "video_player", "flight_finder",
)

_history: list[tuple[str, str]] = []
_hist_lock = threading.Lock()


# ── état du mode ────────────────────────────────────────────────────────────

def is_active() -> bool:
    try:
        from memory.config_manager import get_plugin_setting
        return bool(get_plugin_setting(NS, "active", False))
    except Exception:
        return False


def claude_config() -> dict:
    from memory.config_manager import get_provider_config
    return get_provider_config(PROVIDER_ID)


def set_active(on: bool) -> str:
    """Active ou désactive le mode. Renvoie '' si tout va bien, sinon la raison."""
    from memory.config_manager import (get_plugin_config, get_sidecar_first,
                                       get_sidecar_provider, save_plugin_config,
                                       save_provider_config, save_sidecar_first,
                                       save_sidecar_provider)
    state = get_plugin_config(NS)
    if on:
        if not (claude_config().get("api_key") or "").strip():
            return ("aucune clé API Anthropic n'est enregistrée — colle-la dans "
                    "⚙ → ENGINE & PROVIDERS → Claude (Anthropic)")
        if not state.get("active"):
            # Ce qu'il faudra remettre en sortant du mode.
            save_plugin_config(NS, {"prev_sidecar": get_sidecar_provider(),
                                    "prev_sidecar_first": get_sidecar_first()})
        save_provider_config(PROVIDER_ID, {"model": MODEL})
        save_sidecar_provider(PROVIDER_ID)
        save_sidecar_first(True)
        save_plugin_config(NS, {"active": True, "since": time.strftime("%Y-%m-%d %H:%M")})
    else:
        if state.get("active"):
            save_sidecar_provider(str(state.get("prev_sidecar", PROVIDER_ID) or ""))
            save_sidecar_first(bool(state.get("prev_sidecar_first", False)))
        save_plugin_config(NS, {"active": False})
        with _hist_lock:
            _history.clear()
    return ""


def prompt_addendum() -> str:
    """Ajouté au prompt système de Gemini Live par main.py quand le mode est actif."""
    if not is_active():
        return ""
    return (
        "[MODE CLAUDE ACTIF]\n"
        f"Ton intelligence est maintenant Claude Opus 5.5 d'Anthropic ({MODEL}). "
        "Toi, tu es sa voix : tu écoutes, tu parles, tu fais les gestes simples. Si on te "
        "demande quel modèle tu es, réponds que tu fonctionnes avec Claude Opus 5.5 "
        "d'Anthropic et que Gemini ne sert qu'à la voix.\n"
        "Pour toute demande qui demande de réfléchir, de savoir, de chercher, d'analyser, "
        "de rédiger, de conseiller ou de simuler un appel, appelle l'outil `mode_claude` "
        "au lieu de répondre toi-même : action='demander' (avec profondeur), "
        "action='simulation' pour préparer un appel simulé, action='debrief' pour "
        "évaluer un appel terminé. Garde tes outils habituels pour les commandes simples "
        "et immédiates (volume, ouvrir une app, pause, minuteur…).\n"
        "Pendant que Claude travaille, dis en une phrase qu'il réfléchit, puis attends. "
        "Un message qui commence par [RÉPONSE DE CLAUDE] ou [SIMULATION CLAUDE] est sa "
        "réponse : transmets-la fidèlement, dans la langue de l'utilisateur, sans rien "
        "inventer et SANS rappeler l'outil mode_claude pour ce message."
    )


# ── outils exécutés ici ─────────────────────────────────────────────────────

MEMORY_TOOL = {
    "name": "memoire_jarvis",
    "description": (
        "Cherche dans la mémoire de JARVIS : les faits retenus sur l'utilisateur et ses "
        "projets, et ses propres documents (base de connaissances : guides, scripts "
        "d'appel, procédures, catalogues de formation DPC, Illico, Secure Academy…). "
        "À utiliser AVANT le web pour tout ce qui concerne l'utilisateur, son travail ou "
        "ses organismes."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "requete": {"type": "string", "description": "Ce qu'il faut trouver."},
            "source": {"type": "string", "description": "Optionnel : morceau de chemin pour limiter "
                                                       "la recherche à un dossier (ex. 'illico')."},
        },
        "required": ["requete"],
    },
}

REMEMBER_TOOL = {
    "name": "retenir",
    "description": (
        "Enregistre un fait durable dans la mémoire de JARVIS (préférence, projet, "
        "décision). Seulement pour ce qui comptera encore la semaine prochaine."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "cle": {"type": "string"},
            "valeur": {"type": "string"},
            "categorie": {"type": "string", "description": "ex. notes, preferences, projets"},
        },
        "required": ["cle", "valeur"],
    },
}


def _memory_search(args: dict) -> str:
    query = str(args.get("requete") or "").strip()
    out = []
    try:
        from memory.memory_manager import search_memory
        facts = search_memory(query, limit=10)
        if facts:
            out.append("== Faits retenus ==\n" + facts)
    except Exception as e:
        out.append(f"(mémoire indisponible : {e})")
    try:
        from memory import knowledge
        hits = knowledge.search(query, k=6, source=str(args.get("source") or ""))
        if hits:
            out.append("== Documents ==\n" + knowledge.format_results(hits, limit_chars=9000))
    except Exception as e:
        out.append(f"(base de connaissances indisponible : {e})")
    return "\n\n".join(out) or "Rien trouvé dans la mémoire ni dans les documents."


def _remember(args: dict) -> str:
    try:
        from memory.memory_manager import remember
        return remember(str(args.get("cle") or ""), str(args.get("valeur") or ""),
                        str(args.get("categorie") or "notes"))
    except Exception as e:
        return f"Erreur : impossible d'enregistrer ({e})."


def _jarvis_registry(log):
    from core.action_loader import discover_actions
    def _quiet(m: str) -> None:
        if not m.startswith(("Action loaded", "Action discovery complete")):
            print(f"[claude_brain] {m}")
    reg = discover_actions(_BASE / "actions", logger=_quiet)
    decls = [d for d in reg.get_tool_declarations() if d["name"] in JARVIS_TOOLS]
    return reg, decls


# ── le travail ──────────────────────────────────────────────────────────────

def _system_prompt(kind: str) -> str:
    try:
        from memory.config_manager import get_assistant_name, get_user_name
        name, user = get_assistant_name() or "JARVIS", get_user_name() or ""
    except Exception:
        name, user = "JARVIS", ""
    try:
        from memory.memory_manager import format_memory_for_prompt, load_memory
        mem = format_memory_for_prompt(load_memory())
    except Exception:
        mem = ""
    import platform
    base = (
        f"Tu es le cerveau de {name}, l'assistant personnel de l'utilisateur"
        + (f" ({user})" if user else "") +
        f", et tu fonctionnes avec Claude Opus 5.5 d'Anthropic. Une autre IA (Gemini) "
        "ne te sert que de voix : elle dira à voix haute la partie ORAL de ta réponse.\n"
        f"Ordinateur : {platform.system()} {platform.release()}. "
        f"Date : {time.strftime('%Y-%m-%d')}.\n\n"
        "Comment travailler :\n"
        "- Pour tout ce qui touche l'utilisateur, son travail, ses formations, ses "
        "organismes ou ses scripts, consulte d'abord memoire_jarvis.\n"
        "- Pour les faits récents ou que tu ne connais pas avec certitude, utilise "
        "web_search puis web_fetch ; chrome seulement si une page a besoin de JavaScript "
        "ou d'un clic. Cite tes sources dans le DÉTAIL.\n"
        "- Les outils de l'ordinateur ne servent qu'à ce que l'utilisateur a demandé. Ne "
        "supprime, ne déplace et n'écrase aucun fichier qu'il n'a pas nommé.\n"
        "- Réponds dans la langue de l'utilisateur (français par défaut).\n\n"
        "Format de ta réponse finale, toujours :\n"
        "<oral>2 à 5 phrases naturelles, faites pour être dites à voix haute : pas de "
        "liste, pas de markdown, pas d'URL.</oral>\n"
        "<detail>La version complète pour l'écran, en markdown, avec les sources.</detail>"
    )
    if kind == "simulation":
        base += (
            "\n\nTâche spéciale — PRÉPARER UNE SIMULATION D'APPEL. Construis un "
            "interlocuteur crédible et cohérent à partir des documents de l'utilisateur "
            "(memoire_jarvis) : identité, métier, contexte, humeur, ce qu'il sait et ignore, "
            "2 à 4 objections cachées qui ne sortent que si le vendeur les provoque, "
            "barrages (secrétariat, manque de temps), signaux d'achat, et ce qui le ferait "
            "raccrocher. Ajoute <role>…</role> : les consignes complètes, à la deuxième "
            "personne, que la voix suivra pour jouer ce rôle en temps réel (parler "
            "naturellement, hésitations, interrompre, ne jamais sortir du rôle avant que "
            "l'utilisateur dise « fin de simulation », ne jamais aider le vendeur). Le "
            "DÉTAIL contient la fiche du personnage et la grille d'évaluation."
        )
    elif kind == "debrief":
        base += (
            "\n\nTâche spéciale — DÉBRIEF D'APPEL. Évalue l'appel décrit avec la méthode "
            "et les scripts de l'utilisateur (memoire_jarvis) : note sur 20, points forts, "
            "erreurs précises avec la phrase qu'il aurait fallu dire, objections mal "
            "traitées, et trois exercices pour progresser."
        )
    if mem:
        base += "\n\n== Ce que JARVIS sait de l'utilisateur ==\n" + mem
    return base


def _parse(text: str) -> dict:
    def grab(tag):
        m = re.search(rf"<{tag}>(.*?)</{tag}>", text, re.S)
        return m.group(1).strip() if m else ""
    oral, detail, role = grab("oral"), grab("detail"), grab("role")
    if not oral:
        clean = re.sub(r"</?\w+>", "", text).strip()
        oral = clean[:600]
        detail = detail or clean
    return {"oral": oral, "detail": detail or oral, "role": role}


def ask(question: str, kind: str = "demander", depth: str = "normale",
        player=None, cancel: threading.Event | None = None) -> dict:
    """Un travail complet de Claude. Ne lève jamais : renvoie
    {ok, oral, detail, role, error, rounds, seconds}."""
    t0 = time.monotonic()
    log = (lambda m: player.write_log(m)) if player else (lambda m: print(m))
    cancel = cancel or threading.Event()
    chrome = None
    try:
        import anthropic
        from providers.schema import to_anthropic

        cfg = claude_config()
        key = (cfg.get("api_key") or "").strip()
        if not key:
            return {"ok": False, "error": "aucune clé API Anthropic n'est enregistrée"}
        client = anthropic.Anthropic(api_key=key, timeout=600.0)

        reg, decls = _jarvis_registry(log)
        from plugins._claude_chrome import TOOL as CHROME_TOOL, ChromeSession
        tools = [
            {"type": "web_search_20260318", "name": "web_search", "max_uses": 10},
            {"type": "web_fetch_20260318", "name": "web_fetch", "max_uses": 10},
            MEMORY_TOOL, REMEMBER_TOOL, CHROME_TOOL,
        ] + to_anthropic(decls)
        jarvis_names = {d["name"] for d in decls}

        with _hist_lock:
            past = list(_history)
        ctx = ""
        if past:
            ctx = "Échanges précédents en mode Claude :\n" + "\n".join(
                f"- Q : {q}\n  R : {a}" for q, a in past) + "\n\n"
        label = {"simulation": "Prépare la simulation d'appel suivante",
                 "debrief": "Voici le déroulé de l'appel à évaluer"}.get(kind, "Demande")
        messages = [{"role": "user", "content": f"{ctx}{label} :\n{question}"}]
        effort = "high" if kind in ("simulation", "debrief") else EFFORT.get(depth, "medium")

        rounds = 0
        final = None
        while rounds < _MAX_ROUNDS:
            if cancel.is_set():
                return {"ok": False, "error": "annulé"}
            if time.monotonic() - t0 > _DEADLINE_S:
                break
            rounds += 1
            with client.beta.messages.stream(
                model=MODEL,
                max_tokens=32000,
                system=[{"type": "text", "text": _system_prompt(kind),
                         "cache_control": {"type": "ephemeral"}}],
                messages=messages,
                tools=tools,
                output_config={"effort": effort},
                betas=["server-side-fallback-2026-07-01"],
                fallbacks="default",
            ) as stream:
                msg = stream.get_final_message()
            final = msg

            for b in msg.content:
                if b.type == "server_tool_use":
                    what = (b.input or {}).get("query") or (b.input or {}).get("url") or ""
                    log(f"CLAUDE: {b.name} — {str(what)[:90]}")

            if msg.stop_reason == "refusal":
                cat = getattr(getattr(msg, "stop_details", None), "category", None)
                return {"ok": False, "error": "Claude a refusé cette demande"
                        + (f" ({cat})" if cat else "")}
            if msg.stop_reason == "pause_turn":
                messages.append({"role": "assistant", "content": msg.content})
                continue
            if msg.stop_reason != "tool_use":
                break

            messages.append({"role": "assistant", "content": msg.content})
            results = []
            for b in msg.content:
                if b.type != "tool_use":
                    continue
                args = b.input if isinstance(b.input, dict) else {}
                log(f"CLAUDE: outil {b.name} {json.dumps(args, ensure_ascii=False)[:100]}")
                try:
                    if b.name == "memoire_jarvis":
                        out = _memory_search(args)
                    elif b.name == "retenir":
                        out = _remember(args)
                    elif b.name == "chrome":
                        chrome = chrome or ChromeSession(log=log)
                        out = chrome.run(args)
                    elif b.name in jarvis_names:
                        out = reg.run(b.name, args, {"player": player})
                    else:
                        out = f"Erreur : outil inconnu '{b.name}'."
                    results.append({"type": "tool_result", "tool_use_id": b.id,
                                    "content": str(out)[:20000] or "(vide)"})
                except Exception as e:
                    results.append({"type": "tool_result", "tool_use_id": b.id,
                                    "content": f"Erreur : {type(e).__name__}: {e}"[:600],
                                    "is_error": True})
            messages.append({"role": "user", "content": results})

        text = "".join(b.text for b in (final.content if final else []) if b.type == "text")
        if not text.strip():
            return {"ok": False, "error": "Claude n'a pas produit de réponse"
                    + (" (temps dépassé)" if time.monotonic() - t0 > _DEADLINE_S else "")}
        res = _parse(text)
        with _hist_lock:
            _history.append((question[:300], res["oral"][:500]))
            del _history[:-_HISTORY_KEEP]
        res.update(ok=True, error="", rounds=rounds, seconds=round(time.monotonic() - t0))
        return res
    except Exception as e:
        try:
            from providers.llm_anthropic import _describe
            reason = _describe(e)
        except Exception:
            reason = f"{type(e).__name__}: {e}"
        return {"ok": False, "error": reason}
    finally:
        if chrome is not None:
            chrome.close()
