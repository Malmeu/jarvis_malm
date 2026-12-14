"""formation — run a training session: several candidates, one at a time.

Thin: core/training holds the plan, the step and the answers on disk. This
turns what the model asks for into a move on that session and gives back the
one step to do now. Slow work (plan, marking) runs on a thread and its result
comes back through player.request_say.
"""
from __future__ import annotations

import re
import threading
from pathlib import Path

from core import training
from core.training import prepare
from core.training.engine import Refused, Session

_busy = threading.Lock()


def _say(player, text: str) -> None:
    if player is not None and callable(getattr(player, "request_say", None)):
        try:
            player.request_say(text)
        except Exception as e:                               # noqa: BLE001
            print(f"[Formation] {e}")


def _log(player, text: str) -> None:
    print(f"[Formation] {text}")
    if player is not None:
        try:
            player.write_log(f"SYS: Formation — {text}")
        except Exception:
            pass


def _refresh(player, spoken: str, directive: str) -> str:
    """Start the next step on a clean conversation when the app can rebuild it
    (so nothing said to the last candidate is left in context), else go on."""
    fn = getattr(player, "training_refresh", None)
    if callable(fn):
        fn()
        return (f"[FORMATION] Dis une seule courte phrase : « {spoken} » N'appelle aucun outil et n'ajoute rien : "
                "la consigne suivante arrive toute seule.")
    return directive


def unfinished() -> Session | None:
    """The latest session on disk that can be taken up again. One left running
    by a process that died is paused: nothing restarts by itself."""
    root = training.root()
    if not root.is_dir():
        return None
    for d in sorted((p for p in root.iterdir() if (p / "session.json").exists()), reverse=True):
        try:
            s = Session.load(d)
        except Exception as e:                               # noqa: BLE001
            print(f"[Formation] {d.name} illisible : {e}")
            continue
        if s.data["status"] == "running":
            s.pause()
        if s.data["status"] in ("paused", "ready"):
            return s
    return None


def _session() -> Session | None:
    s = training.current()
    return s if s is not None and s.data["status"] in ("preparing", "ready", "running", "paused") else unfinished()


# ── slow work ───────────────────────────────────────────────────────────────

def _prepare(s: Session, player) -> None:
    try:
        plan = prepare.make_plan(s.data["topic"], s.data["questions_wanted"], training.root())
        (s.path / "plan.md").write_text(prepare.plan_markdown(s.data["topic"], plan), encoding="utf-8")
    except Exception as e:                                   # noqa: BLE001
        s.stop()
        _log(player, f"préparation impossible : {e}")
        _say(player, "[FORMATION] Dis à l'utilisateur, en une phrase, que la séance n'a pas pu être préparée : "
                     f"{str(e)[:200]}. N'invente pas de contenu à la place.")
        return
    s.set_plan(plan)
    if s.data["status"] == "ready":
        _log(player, f"plan prêt, à relire : {s.path / 'plan.md'}")
        _say(player, s.directive())


def _mark(s: Session, index: int, player) -> None:
    if not _busy.acquire(timeout=180):
        return
    try:
        c = s.data["candidates"][index]
        if c["phase"] != "evaluation":
            return
        answers = [dict(a) for a in c["answers"]]
        result = prepare.mark(s.plan, answers)
        if not s.evaluated(index, result, len(answers)):
            return                       # an answer was taken back meanwhile
        s.write_report()
        _log(player, f"{c['name']} : " + (f"{result['total']}/{result['max']}" if result.get("ok")
                                          else f"non noté ({result.get('reason')})"))
        if s.data["status"] == "running" and s.data["index"] == index:
            _say(player, s.directive())
    finally:
        _busy.release()


def _start_marking(s: Session, player) -> None:
    threading.Thread(target=_mark, args=(s, s.data["index"], player), daemon=True, name="formation-mark").start()


# ── the tool ────────────────────────────────────────────────────────────────

def formation(parameters: dict = None, player=None, **_kw) -> str:
    try:
        return _run(parameters or {}, player)
    except Refused as e:
        s = _session()
        return f"[FORMATION] Refusé : {e}" + (f"\n{s.directive()}" if s else "")
    except Exception as e:                                   # noqa: BLE001
        print(f"[Formation] {e!r}")
        return f"The training session failed: {e}. Nothing recorded so far is lost."


def _names(p: dict) -> list[str]:
    raw = p.get("candidates") or ""
    names = raw if isinstance(raw, (list, tuple)) else re.split(r"[,;\n]| et ", str(raw))
    names = [str(n).strip()[:60] for n in names if str(n).strip()]
    try:
        count = max(1, min(20, int(p.get("count") or 0))) if p.get("count") else len(names)
    except (TypeError, ValueError):
        count = len(names)
    count = max(count, len(names))
    return (names + [f"Candidat {i}" for i in range(len(names) + 1, count + 1)])[:20]


def _run(p: dict, player) -> str:
    action = str(p.get("action") or "status").strip().lower()
    s = _session()

    if action == "start":
        if s is not None:
            return (f"[FORMATION] Une séance existe déjà (« {s.data['topic']} », {s.where()}). Demande à l'utilisateur : "
                    "la reprendre (action='resume') ou l'arrêter (action='stop') avant d'en créer une autre.")
        names = _names(p)
        if not names:
            return "[FORMATION] Demande combien de candidats, et leurs prénoms si l'utilisateur veut."
        topic = str(p.get("topic") or "").strip()
        if not topic:
            return "[FORMATION] Demande le sujet de la formation."
        try:
            n = max(3, min(12, int(p.get("questions") or 6)))
        except (TypeError, ValueError):
            n = 6
        s = Session.create(training.root(), topic, names, n)
        training.set_current(s)
        _log(player, f"préparation de « {topic} » pour {len(names)} candidat(s)")
        threading.Thread(target=_prepare, args=(s, player), daemon=True, name="formation-plan").start()
        return s.directive()

    if s is None:
        return "[FORMATION] Aucune séance en cours. action='start' avec topic et candidates (ou count)."
    training.set_current(s)

    if action == "begin":
        s.begin()
        return _refresh(player, "C'est parti.", s.directive())
    if action == "next":
        kind = s.next()
        if kind == "candidate":
            _log(player, s.where())
            return _refresh(player, "Merci. On passe au candidat suivant.", s.directive())
        if kind == "finished":
            return _finish(s, player)
        return s.directive()
    if action == "answer":
        last = s.answer(p.get("number") or 0, str(p.get("text") or ""))
        if last:
            _start_marking(s, player)
        return s.directive()
    if action == "back":
        s.reopen()
        return "[FORMATION] Réponse effacée.\n" + s.directive()
    if action == "absent":
        kind = s.absent()
        return _finish(s, player) if kind == "finished" else _refresh(
            player, "On passe au candidat suivant.", s.directive())
    if action == "rename":
        s.rename(str(p.get("text") or ""))
        return s.directive()
    if action == "pause":
        s.pause()
        return _refresh(player, "Séance en pause, tout est enregistré.", s.directive())
    if action == "resume":
        if s.data["status"] == "ready":
            return s.directive()
        s.resume()
        if s.data["status"] == "running" and s.cand["phase"] == "evaluation":
            _start_marking(s, player)          # interrupted while being marked
        return _refresh(player, "On reprend exactement où on en était.", s.directive())
    if action == "stop":
        s.stop()
        path = s.write_report()
        return _refresh(player, "Séance arrêtée, les réponses sont conservées.",
                        f"[FORMATION] Séance arrêtée. Bilan partiel : {path.name}")
    if action == "results":
        path = s.write_report()
        if player is not None and callable(getattr(player, "show_document", None)):
            player.show_document("Bilan de formation", "markdown", s.report())
        return f"[FORMATION] Bilan affiché et enregistré ({path.name}). Dis-le en une phrase, sans lire les notes à voix haute."
    # status
    return f"[FORMATION] État :\n{s.overview()}\n\n{s.directive()}"


def _finish(s: Session, player) -> str:
    path = s.write_report()
    _log(player, f"séance terminée, bilan : {path}")
    if player is not None and callable(getattr(player, "show_document", None)):
        player.show_document("Bilan de formation", "markdown", s.report())
    return _refresh(player, "La séance est terminée, le bilan est affiché.",
                    f"[FORMATION] Séance terminée. Bilan : {path.name}")


TOOL = {
    "name": "formation",
    "description": (
        "Runs a TRAINING SESSION with several candidates one after another: brief training, oral questionnaire, "
        "evaluation, report. Use it whenever the user wants to train, interview, quiz or evaluate one or more "
        "candidates or trainees ('fais passer 5 candidats', 'forme-les sur le DPC puis évalue-les', 'on reprend la "
        "formation', 'on en était où ?'). Do NOT use this for a live call roleplay ('simulation d\\'appel', "
        "'fais le prospect') — use the module's simulation_appel mode instead (expert_dpc_prospection, "
        "mode_secure_academy, module_illico). It keeps the plan, the current step and every answer on disk, so NEVER run "
        "such a session from memory and never use quiz tools for it. Every result starts with [FORMATION] and tells "
        "you the ONE step to do now: do exactly that, then call the action it names. "
        "start (topic, candidates = comma-separated names or count, questions = number), begin (the user accepted "
        "the plan), next (step done), answer (number = the question's number, text = the candidate's own words), "
        "back (take back the last answer), absent (skip this candidate), rename (text), pause, resume, status (where "
        "are we), results (show the report), stop (only when the user asks to end it)."
    ),
    "brief": "Training session with candidates: start | begin | next | answer | status | pause | resume | results | stop.",
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "enum": ["start", "begin", "next", "answer", "back", "absent", "rename",
                                                  "pause", "resume", "status", "results", "stop"]},
            "topic": {"type": "STRING", "description": "start: the subject, in the user's words"},
            "candidates": {"type": "STRING", "description": "start: names, comma-separated"},
            "count": {"type": "INTEGER", "description": "start: how many candidates, when names are not given"},
            "questions": {"type": "INTEGER", "description": "start: questions per candidate, 3-12 (default 6)"},
            "number": {"type": "INTEGER", "description": "answer: the number of the question being answered"},
            "text": {"type": "STRING", "description": "answer: the candidate's own words; rename: the name"},
        },
        "required": ["action"],
    },
    "handler": formation,
}
