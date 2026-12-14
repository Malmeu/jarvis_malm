"""plugins/_test_ringover.py — vérifier une clé API Ringover, sans rien modifier.

    .venv/bin/python -m plugins._test_ringover            la clé de JARVIS
    .venv/bin/python -m plugins._test_ringover --autre    une autre clé, demandée

Utilise la clé enregistrée dans JARVIS (⚙ → Plugin Settings → Connecteurs MCP) ;
s'il n'y en a pas, la demande sans l'afficher et ne l'enregistre pas.

Uniquement des outils de LECTURE : aucun appel, aucun SMS, aucune modification.
N'affiche que des nombres : ni nom, ni numéro, ni contenu de conversation.
(Le nom commence par « _ » : le chargeur de plugins l'ignore.)
"""
from __future__ import annotations

import getpass
import json
import sys
import time


def _count(text: str) -> str:
    """Combien d'éléments dans une réponse JSON, sans montrer lesquels."""
    try:
        data = json.loads(text)
    except ValueError:
        return f"réponse reçue ({len(text)} caractères)"
    if isinstance(data, list):
        return f"{len(data)} élément(s)"
    if isinstance(data, dict):
        lists = {k: len(v) for k, v in data.items() if isinstance(v, list)}
        if lists:
            return ", ".join(f"{k} : {n}" for k, n in lists.items())
        return f"réponse reçue ({len(data)} champs)"
    return "réponse reçue"


def main() -> int:
    from plugins._mcp_client import HttpServer, call_tool, list_tools
    from plugins.connecteurs_mcp import _is_read_only, _ringover_url
    from memory.config_manager import get_plugin_config

    cfg = get_plugin_config("mcp")
    key = str(cfg.get("ringover_api_key") or "").strip()
    saved = key
    if key and "--autre" not in sys.argv[1:]:
        print("Clé : celle enregistrée dans JARVIS")
    else:
        key = getpass.getpass("Collez la clé API Ringover (rien ne s'affiche), puis Entrée : ").strip()
    if not key:
        print("Aucune clé : test arrêté.")
        return 1
    if saved and key != saved:
        print("Cette clé est DIFFÉRENTE de celle enregistrée dans JARVIS (rien n'est remplacé).")
    elif saved and "--autre" in sys.argv[1:]:
        print("Cette clé est la MÊME que celle enregistrée dans JARVIS.")
    url = _ringover_url(cfg)
    print(f"Serveur : {url}\n")

    server = HttpServer("ringover", url, {"Authorization": key})
    try:
        tools = list_tools(server)
    except Exception as e:                                   # noqa: BLE001
        print(f"✗ Connexion : {e}")
        if "401" in str(e):
            print("  La clé est refusée : vérifiez qu'elle est complète et active, et la région "
                  "(Europe ou États-Unis).")
        return 1
    read = [t for t in tools if _is_read_only(t)]
    print(f"✓ Connexion : {len(tools)} outils autorisés par cette clé "
          f"({len(read)} de lecture, {len(tools) - len(read)} qui agissent)")
    print("  Familles : " + ", ".join(sorted({str(t.get('name', '')).split('.')[0] for t in tools})) + "\n")

    # What any valid key gets, whatever its permissions (Ringover's API docs:
    # campaigns need none, team.get is open to all, webhooks and tags came with
    # a key whose seven categories all answered 403).
    families = {str(t.get("name", "")).split(".")[0] for t in tools}
    if families <= {"campaigns", "tags", "team", "webhooks"}:
        print("! Ce sont les accès de base : pour Ringover, AUCUN droit n'est ouvert sur cette clé.\n")

    by_name = {t.get("name"): t for t in tools}
    failed = passed = 0
    denied: list[str] = []
    for name, label in (("team.get", "Équipe"), ("users.list", "Utilisateurs"),
                        ("numbers.list", "Numéros"), ("contacts.search", "Contacts"),
                        ("calls.search", "Appels récents"), ("calls.current.list", "Appels en cours"),
                        ("transcriptions.search", "Transcriptions"),
                        ("conversations.list", "Conversations"), ("empower.calls.list", "Empower")):
        tool = by_name.get(name)
        if tool is None:
            print(f"– {label} : pas autorisé par cette clé ({name})")
            denied.append(label)
            continue
        if not _is_read_only(tool):                # never call anything that acts
            print(f"– {label} : ignoré, {name} n'est pas annoncé en lecture seule")
            continue
        schema = tool.get("inputSchema") or {}
        args = {"limit": 5} if "limit" in (schema.get("properties") or {}) else {}
        missing = [r for r in schema.get("required") or [] if r not in args]
        if missing:
            print(f"– {label} : demande des paramètres ({', '.join(missing)}), non testé")
            continue
        time.sleep(1.1)                            # Ringover: 1 requête par seconde
        try:
            ok, text = call_tool(server, name, args)
        except Exception as e:                               # noqa: BLE001
            ok, text = False, str(e)
        if ok:
            passed += 1
            print(f"✓ {label} : {_count(text)}")
        else:
            failed += 1
            reason = _count(text) if text[:1] in "{[" else text[:120]
            print(f"✗ {label} : {reason}")

    print(f"\nTerminé : {passed} réussi(s), {failed} en erreur, {len(denied)} non autorisé(s).")
    if denied:
        print("Droits à ouvrir dans Ringover (Dashboard → Developer → API Keys) pour : "
              + ", ".join(denied) + ".")
    return 0 if not failed else 2


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(130)
