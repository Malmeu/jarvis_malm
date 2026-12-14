"""core/training — guided training sessions: several candidates, one at a time.

The voice model cannot keep a long procedure in its head: its context slides,
the connection is rebuilt, and whatever it "remembers" is whatever it last
said. So the procedure is not in its head. `engine.Session` holds the plan, the
step and every answer on disk and hands the model one step at a time;
`prepare` writes the plan and marks the answers; `active()` tells the rest of
the app that nothing else may speak meanwhile.
"""
from __future__ import annotations

import threading
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent.parent / "formations"
_lock = threading.RLock()
_current = None


def root() -> Path:
    return _ROOT


def current():
    """The session being run in this process, or None."""
    return _current


def set_current(session) -> None:
    global _current
    with _lock:
        _current = session


def active() -> bool:
    """True while a session is under way (not paused, not finished): the app's
    own initiatives are held and nothing goes to long-term memory."""
    s = _current
    return s is not None and s.data.get("status") == "running"


def heard(text: str) -> None:
    """Every fragment of speech the server transcribed. Kept as evidence, so an
    answer is what the candidate said and not only what the model reports."""
    s = _current
    if s is not None and active():
        s.hear(text)
