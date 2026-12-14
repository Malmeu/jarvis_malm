"""
Mode Claude — « Jarvis, active le mode Claude ».

Gemini Live garde la voix ; Claude Opus 5.5 devient le cerveau (voir
plugins/_claude_brain.py). Ce fichier ne fait que recevoir l'appel de Gemini,
lancer le travail dans un thread et renvoyer la réponse dans la conversation
quand elle est prête : run() rend la main tout de suite.
"""
from __future__ import annotations

import threading

PLUGIN = {
    "name": "mode_claude",
    "description": (
        "Le MODE CLAUDE : Claude Opus 5.5 d'Anthropic comme cerveau de l'assistant, avec "
        "recherche sur Internet, Chrome en arrière-plan, la mémoire et les documents de "
        "l'utilisateur et des outils de l'ordinateur. "
        "action='activer' quand l'utilisateur dit « active le mode Claude » ; "
        "'desactiver' pour « désactive / quitte le mode Claude » ; 'statut' pour savoir s'il "
        "est actif. Quand le mode est actif : 'demander' pour TOUTE question qui demande de "
        "réfléchir, savoir, chercher, analyser, rédiger ou conseiller (et quand "
        "l'utilisateur dit « demande à Claude ») ; 'simulation' pour préparer une simulation "
        "d'appel réaliste (prospection, vente, DPC, Illico, Secure Academy…) que tu joueras "
        "ensuite ; 'debrief' pour faire évaluer un appel simulé terminé (mets le déroulé de "
        "l'appel dans 'question') ; 'annuler' pour arrêter le travail en cours. La réponse "
        "arrive quelques secondes ou minutes plus tard dans un message [RÉPONSE DE CLAUDE]."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {
                "type": "STRING",
                "enum": ["activer", "desactiver", "statut", "demander",
                         "simulation", "debrief", "annuler"],
                "description": "Ce qu'il faut faire.",
            },
            "question": {
                "type": "STRING",
                "description": "La demande complète de l'utilisateur, avec tout le contexte "
                               "utile (pour demander / simulation / debrief).",
            },
            "profondeur": {
                "type": "STRING",
                "enum": ["rapide", "normale", "approfondie"],
                "description": "rapide = réponse courte ; normale (défaut) ; approfondie = "
                               "vraie recherche sur plusieurs sources.",
            },
        },
        "required": ["action"],
    },
    "tier": "core",
    "brief": "Mode Claude : activer/desactiver/statut, et demander/simulation/debrief à Claude Opus 5.5.",
}

_job: dict = {"thread": None, "cancel": None, "question": ""}
_lock = threading.Lock()


def _busy() -> bool:
    t = _job.get("thread")
    return bool(t and t.is_alive())


def _send_back(player, text: str) -> None:
    """Remet un message dans la conversation, comme le fait la fin d'un quiz."""
    cb = getattr(player, "on_text_command", None) if player else None
    if callable(cb):
        cb(text)


def _worker(kind: str, question: str, depth: str, player, cancel: threading.Event) -> None:
    from plugins._claude_brain import ask
    res = ask(question, kind=kind, depth=depth, player=player, cancel=cancel)
    if cancel.is_set():
        return
    if not res.get("ok"):
        msg = f"Claude n'a pas pu répondre : {res.get('error')}"
        if player:
            player.write_log(f"ERR: {msg}")
        _send_back(player, f"[RÉPONSE DE CLAUDE] Dis simplement à l'utilisateur : {msg}")
        return

    title = {"simulation": "Claude — Simulation d'appel",
             "debrief": "Claude — Débrief d'appel"}.get(kind, "Claude Opus 5.5")
    if player:
        player.write_log(f"CLAUDE: réponse prête ({res['rounds']} tour(s), {res['seconds']} s).")
        player.show_content(title, res["detail"])

    if kind == "simulation" and res.get("role"):
        _send_back(player, (
            "[SIMULATION CLAUDE] Claude a préparé la simulation. Annonce-la en une phrase "
            f"(« {res['oral']} »), puis, dès que l'utilisateur commence l'appel, joue ce rôle "
            "jusqu'à ce qu'il dise « fin de simulation ». Ensuite propose le débrief "
            "(mode_claude action='debrief' avec le déroulé complet de l'appel).\n\n"
            f"CONSIGNES DU RÔLE :\n{res['role']}"))
    else:
        _send_back(player, (
            "[RÉPONSE DE CLAUDE] Dis ceci à l'utilisateur, naturellement et sans rien "
            "ajouter ; le détail est affiché à l'écran. Ne rappelle pas mode_claude pour ce "
            f"message.\n\n{res['oral']}"))


def run(parameters: dict, player=None, session_memory=None) -> str:
    try:
        from plugins import _claude_brain as brain
    except Exception as e:
        return f"Le mode Claude ne peut pas se charger : {e}"

    action = str(parameters.get("action") or "").strip().lower()
    question = str(parameters.get("question") or "").strip()
    depth = str(parameters.get("profondeur") or "normale").strip().lower()

    try:
        if action == "activer":
            err = brain.set_active(True)
            if err:
                return f"Je ne peux pas activer le mode Claude : {err}."
            if player:
                player.write_log(f"SYS: Mode Claude activé — cerveau : {brain.MODEL}.")
            return ("Mode Claude activé. " + brain.prompt_addendum() +
                    "\nConfirme à l'utilisateur en une phrase que tu fonctionnes maintenant "
                    "avec Claude Opus 5.5.")
        if action == "desactiver":
            with _lock:
                if _job.get("cancel"):
                    _job["cancel"].set()
            brain.set_active(False)
            if player:
                player.write_log("SYS: Mode Claude désactivé.")
            return ("Mode Claude désactivé : réponds de nouveau toi-même, sans appeler "
                    "mode_claude, et ignore les consignes [MODE CLAUDE ACTIF].")
        if action == "statut":
            on = brain.is_active()
            busy = f" Claude travaille sur : « {_job['question'][:80]} »." if _busy() else ""
            return (f"Le mode Claude est {'actif' if on else 'inactif'}"
                    f"{f' ({brain.MODEL})' if on else ''}.{busy}")
        if action == "annuler":
            with _lock:
                if not _busy():
                    return "Claude n'a aucun travail en cours."
                _job["cancel"].set()
            return "J'ai arrêté le travail de Claude."

        if action in ("demander", "simulation", "debrief"):
            if not question:
                return "Il me faut la demande complète dans 'question'."
            if not brain.is_active():
                err = brain.set_active(True)
                if err:
                    return f"Je ne peux pas utiliser Claude : {err}."
            with _lock:
                if _busy():
                    return (f"Claude travaille encore sur « {_job['question'][:80]} ». "
                            "Dis à l'utilisateur d'attendre ou propose d'annuler.")
                cancel = threading.Event()
                t = threading.Thread(target=_worker, name="claude-brain", daemon=True,
                                     args=(action, question, depth, player, cancel))
                _job.update(thread=t, cancel=cancel, question=question)
                t.start()
            if player:
                player.write_log(f"CLAUDE: je réfléchis — {question[:90]}")
            return ("Claude réfléchit. Dis-le en une courte phrase, puis attends le message "
                    "[RÉPONSE DE CLAUDE] sans répondre à la question toi-même.")
        return "Action inconnue : activer, desactiver, statut, demander, simulation, debrief ou annuler."
    except Exception as e:
        return f"Le mode Claude a rencontré une erreur : {e}"
