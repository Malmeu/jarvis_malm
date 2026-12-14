"""plugins/connecteurs_mcp.py — brancher JARVIS sur des serveurs MCP (Ringover, etc.).

Un serveur MCP expose des « outils » qu'un assistant peut appeler : chercher un
contact Ringover, lister les derniers appels, lire une transcription, lancer un
rappel… Ce plugin donne à JARVIS un seul outil, `connecteurs_mcp`, qui sait :

    servers   lister les serveurs configurés
    tools     chercher un outil sur un serveur (par mot-clé)
    describe  voir les paramètres exacts d'un outil
    call      appeler un outil

Un seul outil plutôt qu'un par outil MCP : Ringover à lui seul en expose 111,
et une session vocale ne peut pas en déclarer autant.

CONFIGURATION
    • Ringover : ⚙ → réglages des plugins → « Connecteurs MCP » : la clé API
      Ringover (Dashboard → Developer → API Keys) et la région. Rien d'autre.
    • Tout autre serveur : config/mcp_servers.json, au format de Claude
      Desktop / Cursor ({"mcpServers": {...}}) — un bloc copié du README d'un
      serveur MCP fonctionne tel quel. Voir plugins/_mcp_client.py.

SÉCURITÉ
    Un outil qui ne fait que lire (chercher, lister, obtenir) s'exécute tout de
    suite. Un outil qui écrit ou agit (appeler, envoyer, supprimer, modifier)
    passe par la confirmation à l'écran de core/confirm.py : c'est l'utilisateur
    qui appuie sur CONFIRMER, jamais le modèle.
"""
from __future__ import annotations

import json
import re
import threading
import time
from pathlib import Path

PLUGIN = {
    "name": "connecteurs_mcp",
    "description": (
        "Accède aux applications connectées par MCP — notamment RINGOVER (téléphonie : "
        "contacts, historique d'appels, transcriptions, rappels, SMS, utilisateurs) et "
        "tout autre serveur MCP configuré. Utilise-le dès que l'utilisateur parle de "
        "Ringover, de ses appels pros, de ses contacts Ringover ou d'une application "
        "connectée. Méthode : 1) action='tools' avec server et un mot-clé dans 'query' "
        "(ex. 'contact', 'calls', 'sms') pour trouver le bon outil ; 2) si besoin "
        "action='describe' pour voir ses paramètres ; 3) action='call' avec 'tool' et "
        "'arguments' (un objet JSON écrit en texte, ex. '{\"query\": \"Dupont\"}'). "
        "action='servers' liste les serveurs. N'invente jamais un nom d'outil : "
        "cherche-le d'abord. Les outils qui agissent (appeler, envoyer, supprimer) "
        "demandent une confirmation à l'écran : dis-le à l'utilisateur, ne prétends "
        "pas que c'est fait."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "enum": ["servers", "tools", "describe", "call"],
                       "description": "servers | tools | describe | call"},
            "server": {"type": "STRING",
                       "description": "Nom du serveur, ex. 'ringover'. Facultatif s'il n'y en a qu'un."},
            "query": {"type": "STRING",
                      "description": "Pour tools : mot-clé pour filtrer les outils."},
            "tool": {"type": "STRING", "description": "Pour describe / call : nom exact de l'outil."},
            "arguments": {"type": "STRING",
                          "description": "Pour call : les arguments, en objet JSON écrit en texte."},
        },
        "required": ["action"],
    },
    "behavior": "NON_BLOCKING",
    "scheduling": "WHEN_IDLE",
}


def _test(values: dict):
    """Bouton TEST des réglages : se connecte à Ringover et compte les outils."""
    key = str(values.get("ringover_api_key") or "").strip()
    if not key:
        return False, "Collez d'abord la clé API Ringover."
    try:
        from plugins._mcp_client import HttpServer, list_tools
        tools = list_tools(HttpServer("ringover", _ringover_url(values), {"Authorization": key}))
    except Exception as e:                                   # noqa: BLE001
        return False, f"Échec : {e}"
    writes = sum(1 for t in tools if not _is_read_only(t))
    _reset()
    return True, f"Connecté : {len(tools)} outils Ringover ({writes} qui agissent)."


PLUGIN_SETTINGS = {
    "namespace": "mcp",
    "title": "Connecteurs MCP",
    "fields": [
        {"key": "ringover_api_key", "label": "Clé API Ringover", "type": "password",
         "placeholder": "Dashboard Ringover → Developer → API Keys"},
        {"key": "ringover_region", "label": "Région Ringover", "type": "choice",
         "options": ["Europe", "États-Unis"], "default": "Europe"},
    ],
    "action": {"label": "TESTER RINGOVER", "run": _test},
}

_BASE = Path(__file__).resolve().parent.parent
SERVERS_FILE = _BASE / "config" / "mcp_servers.json"
_TOOLS_TTL = 600.0
_MAX_REPLY = 3500

_lock = threading.Lock()
_servers: dict = {}               # name -> server object
_tools: dict = {}                 # name -> (fetched_at, [tool dicts])
_config_sig = None


def _ringover_url(values: dict) -> str:
    region = str(values.get("ringover_region") or "").strip().lower()
    us = "unis" in region or region in ("us", "usa")
    return ("https://public-api-us.ringover.com/mcp" if us
            else "https://public-api.ringover.com/mcp")


def _config() -> dict:
    """Every configured server: Ringover from the settings, the rest from the file."""
    specs: dict = {}
    try:
        from memory.config_manager import get_plugin_config
        rv = get_plugin_config("mcp")
    except Exception:
        rv = {}
    key = str(rv.get("ringover_api_key") or "").strip()
    if key:
        specs["ringover"] = {"url": _ringover_url(rv), "headers": {"Authorization": key}}
    if SERVERS_FILE.exists():
        try:
            data = json.loads(SERVERS_FILE.read_text(encoding="utf-8"))
            for name, spec in (data.get("mcpServers") or {}).items():
                if isinstance(spec, dict) and not spec.get("disabled"):
                    specs[str(name)] = spec
        except Exception as e:                               # noqa: BLE001
            print(f"[MCP] {SERVERS_FILE.name} illisible : {e}")
    return specs


def _reset() -> None:
    global _config_sig
    with _lock:
        for s in _servers.values():
            try:
                s.close()
            except Exception:
                pass
        _servers.clear()
        _tools.clear()
        _config_sig = None


def _server(name: str):
    """The live server object for `name`, rebuilt if the configuration changed."""
    global _config_sig
    from plugins._mcp_client import McpError, make_server
    specs = _config()
    sig = json.dumps(specs, sort_keys=True)
    if sig != _config_sig:
        _reset()
        _config_sig = sig
    if not specs:
        raise McpError("aucun serveur MCP n'est configuré (⚙ → Connecteurs MCP, "
                       "ou config/mcp_servers.json)")
    if not name:
        if len(specs) > 1:
            raise McpError("plusieurs serveurs : précisez 'server' parmi " + ", ".join(specs))
        name = next(iter(specs))
    match = next((n for n in specs if n.lower() == name.lower()), None)
    if match is None:
        raise McpError(f"serveur inconnu « {name} » ; serveurs : {', '.join(specs)}")
    with _lock:
        if match not in _servers:
            _servers[match] = make_server(match, specs[match])
        return match, _servers[match]


def _tool_list(name: str, server) -> list[dict]:
    from plugins._mcp_client import list_tools
    hit = _tools.get(name)
    if hit and time.time() - hit[0] < _TOOLS_TTL:
        return hit[1]
    tools = list_tools(server)
    _tools[name] = (time.time(), tools)
    return tools


_READ_WORDS = {"search", "get", "list", "read", "find", "fetch", "query", "describe",
               "check", "lookup", "show", "count", "status", "info"}


def _is_read_only(tool: dict) -> bool:
    ann = tool.get("annotations") or {}
    if isinstance(ann, dict) and "readOnlyHint" in ann:
        return bool(ann["readOnlyHint"])
    words = [w for w in re.split(r"[._\-/ ]+", str(tool.get("name", "")).lower()) if w]
    return bool(words) and (words[-1] in _READ_WORDS or words[0] in _READ_WORDS)


def _required(tool: dict) -> str:
    schema = tool.get("inputSchema") or {}
    req = schema.get("required") or []
    return ", ".join(req) if req else "aucun"


def _clip(text: str) -> str:
    text = text or ""
    return text if len(text) <= _MAX_REPLY else text[:_MAX_REPLY] + " […tronqué]"


def _say(player, text: str) -> None:
    if player is not None and callable(getattr(player, "request_say", None)):
        try:
            player.request_say(text)
        except Exception:
            pass


def _log(player, text: str) -> None:
    if player is not None:
        try:
            player.write_log(f"MCP: {text}")
        except Exception:
            pass


def run(parameters: dict, player=None, session_memory=None) -> str:
    try:
        return _run(parameters or {}, player)
    except Exception as e:                                   # noqa: BLE001
        return f"Connecteur MCP : {e}"


def _run(params: dict, player) -> str:
    from plugins._mcp_client import call_tool
    action = str(params.get("action") or "servers").strip().lower()

    if action == "servers":
        specs = _config()
        if not specs:
            return ("Aucun connecteur MCP n'est configuré. Pour Ringover : ⚙ → réglages "
                    "des plugins → Connecteurs MCP, collez la clé API.")
        rows = [f"{n} ({'HTTP' if s.get('url') else 'local'})" for n, s in specs.items()]
        return "Serveurs MCP : " + " ; ".join(rows) + "."

    name, server = _server(str(params.get("server") or "").strip())

    if action == "tools":
        tools = _tool_list(name, server)
        q = str(params.get("query") or "").strip().lower()
        if q:
            terms = q.split()
            tools = [t for t in tools if all(w in (str(t.get("name", "")) + " " +
                     str(t.get("description", ""))).lower() for w in terms)] or \
                    [t for t in tools if any(w in (str(t.get("name", "")) + " " +
                     str(t.get("description", ""))).lower() for w in terms)]
        if not tools:
            return f"Aucun outil ne correspond à « {q} » sur {name}."
        lines = [f"- {t.get('name')} [{'lecture' if _is_read_only(t) else 'ACTION'}] : "
                 f"{str(t.get('description') or '').strip()[:140]} (requis : {_required(t)})"
                 for t in tools[:25]]
        more = f"\n…et {len(tools) - 25} autres, affinez 'query'." if len(tools) > 25 else ""
        return f"Outils de {name} :\n" + "\n".join(lines) + more

    tool_name = str(params.get("tool") or "").strip()
    tools = _tool_list(name, server)
    tool = next((t for t in tools if t.get("name") == tool_name), None)
    if tool is None:
        return (f"L'outil « {tool_name} » n'existe pas sur {name}. "
                "Cherchez-le avec action='tools'.")

    if action == "describe":
        schema = json.dumps(tool.get("inputSchema") or {}, ensure_ascii=False)
        return _clip(f"{tool_name} — {tool.get('description') or ''}\nParamètres : {schema}")

    if action != "call":
        return f"Action inconnue : {action}."

    raw = params.get("arguments")
    if isinstance(raw, dict):
        args = raw
    else:
        try:
            args = json.loads(raw) if str(raw or "").strip() else {}
        except ValueError:
            return "Les arguments doivent être un objet JSON valide, par exemple {\"query\": \"Dupont\"}."
    if not isinstance(args, dict):
        return "Les arguments doivent être un objet JSON (entre accolades)."

    if _is_read_only(tool):
        ok, text = call_tool(server, tool_name, args)
        _log(player, f"{name}.{tool_name} → {'ok' if ok else 'erreur'}")
        return _clip(text) if ok else f"Erreur de {tool_name} : {_clip(text)}"

    # An action with consequences: the user confirms on the HUD.
    from core import confirm
    pending = confirm.pending_title()
    if pending:
        return f"Une autre confirmation est déjà affichée ({pending}). Réessayez après."
    detail = json.dumps(args, ensure_ascii=False)[:300]

    def _do() -> str:
        try:
            ok, text = call_tool(server, tool_name, args)
        except Exception as e:                               # noqa: BLE001
            ok, text = False, str(e)
        _say(player, ("Dis à l'utilisateur, en une ou deux phrases, le résultat de "
                      f"l'action {tool_name} sur {name} : "
                      f"{'réussie' if ok else 'échec'} — {text[:600]}"))
        return ("OK" if ok else "Échec") + f" : {text[:200]}"

    return confirm.request(f"mcp-{name}-{tool_name}", f"{name} : {tool_name}", detail, _do)
