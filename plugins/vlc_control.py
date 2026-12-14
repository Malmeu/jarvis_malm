"""plugins/vlc_control.py — Piloter l'application VLC sur Mac.

JARVIS peut ouvrir quelque chose dans VLC (fichier, lien, flux réseau, vidéo
YouTube ou recherche YouTube) puis le contrôler : lecture, pause, stop, piste
suivante / précédente, avance / recul, aller à une position, volume, muet,
plein écran, et dire ce qui est en cours.

Tout passe par le dictionnaire AppleScript de VLC (`osascript`). Les valeurs
viennent en arguments du script (`on run argv`), jamais collées dans son texte,
donc un nom de fichier avec des guillemets ne peut rien casser.

Chaque commande relit l'état de VLC après coup : la réponse dit ce que VLC
rapporte, pas ce qui a été demandé.

YOUTUBE
    YouTube sert l'image et le son en deux flux séparés. Le résolveur du lecteur
    du HUD (actions/video_player.py, via yt-dlp) donne les deux ; on les remet à
    VLC dans une petite playlist .xspf avec l'option `input-slave`, qui joue le
    son en même temps que l'image. La résolution prend quelques secondes, elle
    tourne donc sur un thread et `run()` répond tout de suite.
"""
from __future__ import annotations

import platform
import re
import subprocess
import tempfile
import threading
import time
from pathlib import Path
from xml.sax.saxutils import escape

PLUGIN = {
    "name": "vlc_control",
    "description": (
        "Pilote l'application VLC media player sur ce Mac. À utiliser UNIQUEMENT "
        "quand l'utilisateur parle de VLC ('ouvre ça dans VLC', 'mets pause sur VLC', "
        "'monte le son de VLC', 'plein écran VLC', 'qu'est-ce qui passe sur VLC'). "
        "Pour une vidéo sur l'écran de l'assistant (le HUD), utiliser video_player, "
        "pas cet outil. "
        "action='open' avec 'source' : le chemin complet d'un fichier de cet "
        "ordinateur (si tu ne l'as pas, trouve-le d'abord avec file_controller "
        "action='find' — n'invente jamais de chemin), un lien (http, rtsp, m3u8…), "
        "un lien YouTube, ou une description à chercher sur YouTube. "
        "Ensuite : 'play', 'pause', 'toggle', 'stop', 'next', 'previous', "
        "'forward' / 'back' avec seconds (défaut 10), 'seek_to' avec position "
        "('1:20' ou secondes), 'volume' avec level en pourcentage (0 à 200, 100 = "
        "normal), 'volume_up', 'volume_down', 'mute', 'unmute', 'fullscreen', "
        "'windowed', 'status', 'quit'. "
        "Quand la réponse contient 'status=opening', dis en une phrase courte que "
        "tu l'ouvres dans VLC, sans rappeler l'outil."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {
                "type": "STRING",
                "description": "Ce qu'il faut faire dans VLC.",
                "enum": ["open", "play", "pause", "toggle", "stop", "next",
                         "previous", "forward", "back", "seek_to", "volume",
                         "volume_up", "volume_down", "mute", "unmute",
                         "fullscreen", "windowed", "status", "quit"],
            },
            "source": {
                "type": "STRING",
                "description": ("Pour action='open' : chemin de fichier, lien, lien "
                                "YouTube ou recherche YouTube, tel que l'utilisateur l'a dit."),
            },
            "seconds": {
                "type": "NUMBER",
                "description": "Pour forward / back : nombre de secondes (défaut 10).",
            },
            "position": {
                "type": "STRING",
                "description": "Pour seek_to : '1:20', '1:02:03' ou un nombre de secondes.",
            },
            "level": {
                "type": "NUMBER",
                "description": "Pour volume : pourcentage de 0 à 200 (100 = volume normal).",
            },
        },
        "required": ["action"],
    },
}

_APP = "VLC"
_YT = re.compile(r"(youtube\.com/|youtu\.be/)", re.I)
_SCHEME = re.compile(r"^[a-z][a-z0-9+.-]*://", re.I)

# Every open request gets a number; a later one (or a 'stop') abandons a
# YouTube resolution still in flight, so an old video never pops up late.
_open_lock = threading.Lock()
_open_seq = 0


# ── AppleScript ──────────────────────────────────────────────────────────────

def _osa(script: str, *args: str, timeout: float = 5.0) -> tuple[bool, str]:
    """Run an AppleScript with `args` as argv. (ok, stdout or error text)."""
    try:
        res = subprocess.run(["osascript", "-e", script, *[str(a) for a in args]],
                             capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return False, "VLC n'a pas répondu à temps"
    except Exception as e:                                   # noqa: BLE001
        return False, str(e)
    if res.returncode != 0:
        err = (res.stderr or "").strip()
        print(f"[vlc_control] osascript failed: {err}")
        if "-1743" in err:
            err = ("macOS n'autorise pas encore JARVIS à piloter VLC — "
                   "Réglages Système → Confidentialité et sécurité → Automatisation")
        return False, err or f"osascript a renvoyé le code {res.returncode}"
    return True, res.stdout.strip()


def _running() -> bool:
    ok, out = _osa(f'return application "{_APP}" is running')
    return ok and out == "true"


def _installed() -> bool:
    ok, _ = _osa(f'return id of application "{_APP}"')
    return ok


_STATE_SCRIPT = f"""
tell application "{_APP}"
    set n to ""
    set d to -1
    set t to -1
    try
        set n to (name of current item) as text
    end try
    try
        set d to (duration of current item) as integer
    end try
    try
        set t to (current time) as integer
    end try
    set AppleScript's text item delimiters to (ASCII character 31)
    return {{playing as text, n, d as text, t as text, audio volume as text, muted as text, fullscreen mode as text}} as text
end tell
"""


def _state() -> dict | None:
    """What VLC reports now, or None when it cannot be read."""
    ok, out = _osa(_STATE_SCRIPT)
    if not ok:
        return None
    parts = out.split(chr(31))
    if len(parts) < 7:
        return None

    def num(s):
        try:
            return int(float(s))
        except ValueError:
            return -1

    return {"playing": parts[0] == "true", "name": parts[1],
            "duration": num(parts[2]), "time": num(parts[3]),
            "volume": num(parts[4]), "muted": parts[5] == "true",
            "fullscreen": parts[6] == "true"}


def _tell(command: str) -> tuple[bool, str]:
    return _osa(f'tell application "{_APP}" to {command}')


# ── helpers ──────────────────────────────────────────────────────────────────

def _clock(seconds: int) -> str:
    seconds = max(0, int(seconds))
    h, rest = divmod(seconds, 3600)
    m, s = divmod(rest, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def _parse_position(value) -> int | None:
    if value is None or value == "":
        return None
    if isinstance(value, (int, float)):
        return max(0, int(value))
    text = str(value).strip().replace("h", ":").replace("m", ":").rstrip("s:")
    try:
        total = 0
        for part in text.split(":"):
            total = total * 60 + int(float(part or 0))
        return max(0, total)
    except ValueError:
        return None


def _volume_pct(raw: int) -> int:
    return round(raw * 100 / 256) if raw >= 0 else -1


def _local_file(text: str) -> Path | None:
    raw = (text or "").strip().strip('"').strip("'")
    if raw.lower().startswith("file://"):
        from urllib.parse import unquote, urlparse
        raw = unquote(urlparse(raw).path)
    if not raw:
        return None
    try:
        p = Path(raw).expanduser()
        return p.resolve() if p.exists() else None
    except (OSError, ValueError):
        return None


def _log(player, text: str) -> None:
    if player is not None:
        try:
            player.write_log(f"VLC: {text}")
        except Exception:
            pass


def _say(player, instruction: str) -> None:
    if player is not None and callable(getattr(player, "request_say", None)):
        try:
            player.request_say(instruction)
        except Exception:
            pass


def _begin_open() -> int:
    global _open_seq
    with _open_lock:
        _open_seq += 1
        return _open_seq


def _still_wanted(token: int) -> bool:
    with _open_lock:
        return token == _open_seq


def _wait_for_item(previous_name: str, timeout: float = 8.0) -> dict | None:
    """Poll until VLC shows a new current item (or the timeout passes)."""
    deadline = time.time() + timeout
    st = None
    while time.time() < deadline:
        time.sleep(0.5)
        st = _state()
        if st and st["name"] and (st["name"] != previous_name or st["playing"]):
            return st
    return st if st and st["name"] else None


# ── open ─────────────────────────────────────────────────────────────────────

def _open_file(path: Path) -> tuple[bool, str]:
    try:
        res = subprocess.run(["open", "-a", _APP, str(path)],
                             capture_output=True, text=True, timeout=8)
    except Exception as e:                                   # noqa: BLE001
        return False, str(e)
    if res.returncode != 0:
        err = (res.stderr or "").strip()
        print(f"[vlc_control] open failed: {err}")
        return False, err or f"open a renvoyé le code {res.returncode}"
    return True, ""


def _open_url(url: str) -> tuple[bool, str]:
    return _osa(f'on run argv\ntell application "{_APP}"\nactivate\nOpenURL (item 1 of argv)\nend tell\nend run', url,
                timeout=10)


def _youtube_playlist(video: str, audio: str, title: str) -> Path:
    """A one-item .xspf that plays `video` with `audio` alongside it."""
    folder = Path(tempfile.gettempdir()) / "jarvis_vlc"
    folder.mkdir(exist_ok=True)
    for old in folder.glob("*.xspf"):          # stream links expire anyway
        try:
            old.unlink()
        except OSError:
            pass
    option = (f"<vlc:option>input-slave={escape(audio)}</vlc:option>"
              if audio else "")
    xml = ('<?xml version="1.0" encoding="UTF-8"?>\n'
           '<playlist xmlns="http://xspf.org/ns/0/" '
           'xmlns:vlc="http://www.videolan.org/vlc/playlist/ns/0/" version="1">\n'
           '<trackList><track>'
           f"<location>{escape(video)}</location>"
           f"<title>{escape(title or 'YouTube')}</title>"
           '<extension application="http://www.videolan.org/vlc/playlist/0">'
           f"<vlc:id>0</vlc:id>{option}</extension>"
           "</track></trackList></playlist>\n")
    path = folder / f"youtube-{int(time.time())}.xspf"
    path.write_text(xml, encoding="utf-8")
    return path


def _open_youtube(player, source: str, token: int) -> None:
    """The slow part: resolve with yt-dlp, hand it to VLC, check it arrived."""
    try:
        from actions.video_player import _resolve_youtube
        video, audio, title, err = _resolve_youtube(source)
    except Exception as e:                                   # noqa: BLE001
        video = audio = title = ""
        err = str(e)

    if not _still_wanted(token):
        return
    if not video:
        _log(player, f"échec YouTube : {err}")
        _say(player, "Dis à l'utilisateur, en une phrase courte, que "
                     f"« {source} » n'a pas pu être ouvert dans VLC ({err}).")
        return

    before = (_state() or {}).get("name", "") if _running() else ""
    try:
        ok, err = _open_file(_youtube_playlist(video, audio, title))
    except Exception as e:                                   # noqa: BLE001
        ok, err = False, str(e)
    if not ok:
        _log(player, f"échec d'ouverture : {err}")
        _say(player, f"Dis à l'utilisateur, en une phrase courte, que VLC n'a pas pu ouvrir la vidéo ({err}).")
        return

    st = _wait_for_item(before, timeout=12)
    if st and st["playing"]:
        _log(player, f"lecture de « {title or st['name']} »")
    else:
        _log(player, f"« {title} » envoyé à VLC, lecture non confirmée")
        _say(player, "Dis à l'utilisateur, en une phrase courte, que la vidéo a été "
                     "envoyée à VLC mais que la lecture n'a pas démarré pour l'instant.")


def _open(source: str, player) -> str:
    source = (source or "").strip()
    if not source:
        return "Dites-moi quoi ouvrir dans VLC : un fichier, un lien ou une recherche YouTube."

    path = _local_file(source)
    if path is not None:
        _begin_open()
        before = (_state() or {}).get("name", "") if _running() else ""
        ok, err = _open_file(path)
        if not ok:
            return f"VLC n'a pas pu ouvrir {path.name} : {err}"
        st = _wait_for_item(before, timeout=4)
        if st and st["name"]:
            _log(player, f"ouvert {path.name}")
            return f"{path.name} est ouvert dans VLC{'' if st['playing'] else ', en pause'}."
        return f"{path.name} a été envoyé à VLC, mais je n'ai pas encore pu confirmer la lecture."

    if _YT.search(source) or not _SCHEME.match(source):
        if not _SCHEME.match(source) and source.startswith(("/", "~", ".")):
            return f"Je ne trouve pas le fichier {source}. Vérifiez le chemin."
        threading.Thread(target=_open_youtube, args=(player, source, _begin_open()),
                         daemon=True, name="vlc-youtube").start()
        return "status=opening — recherche de la vidéo YouTube et ouverture dans VLC."

    _begin_open()
    before = (_state() or {}).get("name", "") if _running() else ""
    ok, err = _open_url(source)
    if not ok:
        return f"VLC n'a pas pu ouvrir ce lien : {err}"
    st = _wait_for_item(before, timeout=4)
    if st and st["name"]:
        return f"Le lien est ouvert dans VLC : {st['name']}."
    return "Le lien a été envoyé à VLC ; la lecture n'est pas encore confirmée (un flux peut mettre quelques secondes)."


# ── controls ─────────────────────────────────────────────────────────────────

def _control(action: str, params: dict) -> str:
    if not _running():
        return "VLC n'est pas ouvert. Dites-moi quoi y lire et je l'ouvre."
    st = _state()
    if st is None:
        return "Je n'arrive pas à lire l'état de VLC."

    if action == "status":
        if not st["name"]:
            return "VLC est ouvert mais rien n'est chargé."
        where = ""
        if st["time"] >= 0:
            where = f", à {_clock(st['time'])}"
            if st["duration"] > 0:
                where += f" sur {_clock(st['duration'])}"
        sound = "muet" if st["muted"] else f"volume {_volume_pct(st['volume'])} %"
        return (f"{'Lecture' if st['playing'] else 'En pause'} : {st['name']}{where}, {sound}.")

    if action in ("play", "pause", "toggle"):
        want = {"play": True, "pause": False}.get(action, not st["playing"])
        if st["playing"] == want:
            return "C'est déjà en lecture." if want else "C'est déjà en pause."
        ok, err = _tell("play")                    # VLC's 'play' toggles
        if not ok:
            return f"VLC a refusé : {err}"
        time.sleep(0.4)
        after = _state() or {}
        if after.get("playing") == want:
            return "Lecture reprise." if want else "Mis en pause."
        return "Commande envoyée à VLC, mais il ne confirme pas encore le changement."

    if action == "stop":
        _begin_open()
        ok, err = _tell("stop")
        return "Lecture arrêtée." if ok else f"VLC a refusé : {err}"

    if action in ("next", "previous"):
        before = st["name"]
        ok, err = _tell(action)
        if not ok:
            return f"VLC a refusé : {err}"
        time.sleep(0.6)
        after = _state() or {}
        if after.get("name") and after["name"] != before:
            return f"Maintenant : {after['name']}."
        return "Il n'y a pas d'élément " + ("suivant." if action == "next" else "précédent.")

    if action in ("forward", "back", "seek_to"):
        if st["time"] < 0:
            return "Rien n'est en lecture dans VLC."
        if action == "seek_to":
            target = _parse_position(params.get("position") or params.get("seconds"))
            if target is None:
                return "À quelle position ? Par exemple 1:20."
        else:
            try:
                amount = abs(float(params.get("seconds") or 10))
            except (TypeError, ValueError):
                amount = 10
            target = st["time"] + int(amount if action == "forward" else -amount)
        target = max(0, target)
        if st["duration"] > 0:
            target = min(target, max(0, st["duration"] - 1))
        ok, err = _osa(f'on run argv\ntell application "{_APP}" to set current time to (item 1 of argv as integer)\nend run',
                       str(target))
        if not ok:
            return f"VLC a refusé : {err}"
        time.sleep(0.3)
        after = _state() or {}
        return f"Position : {_clock(after.get('time', target))}."

    if action in ("volume", "volume_up", "volume_down"):
        if action == "volume":
            try:
                pct = float(params.get("level"))
            except (TypeError, ValueError):
                return "Quel volume ? Un pourcentage de 0 à 200."
            raw = int(max(0.0, min(200.0, pct)) * 256 / 100)
            ok, err = _osa(f'on run argv\ntell application "{_APP}" to set audio volume to (item 1 of argv as integer)\nend run',
                           str(raw))
        else:
            ok, err = _tell("volumeUp" if action == "volume_up" else "volumeDown")
        if not ok:
            return f"VLC a refusé : {err}"
        time.sleep(0.2)
        after = _state() or {}
        return f"Volume de VLC : {_volume_pct(after.get('volume', -1))} %."

    if action in ("mute", "unmute"):
        want = action == "mute"
        if st["muted"] == want:
            return "VLC est déjà muet." if want else "Le son de VLC est déjà actif."
        ok, err = _tell("mute")                    # toggles
        if not ok:
            return f"VLC a refusé : {err}"
        time.sleep(0.2)
        after = _state() or {}
        if after.get("muted") == want:
            return "VLC est en muet." if want else "Son de VLC rétabli."
        return "Commande envoyée, mais VLC ne confirme pas le changement."

    if action in ("fullscreen", "windowed"):
        want = action == "fullscreen"
        ok, err = _tell(f"set fullscreen mode to {'true' if want else 'false'}")
        if not ok:
            return f"VLC a refusé : {err}"
        time.sleep(0.5)
        after = _state() or {}
        if after.get("fullscreen") == want:
            return "VLC est en plein écran." if want else "VLC est revenu en fenêtre."
        return "Commande envoyée, mais VLC ne confirme pas le changement (il faut une vidéo en cours)."

    if action == "quit":
        _begin_open()
        ok, err = _tell("quit")
        if not ok:
            return f"VLC a refusé de quitter : {err}"
        for _ in range(10):
            time.sleep(0.3)
            if not _running():
                return "VLC est fermé."
        return "J'ai demandé à VLC de quitter, mais il est encore ouvert."

    return f"Action VLC inconnue : {action}."


# ── entry point ──────────────────────────────────────────────────────────────

def run(parameters: dict, player=None, session_memory=None) -> str:
    try:
        if platform.system() != "Darwin":
            return "Le pilotage de VLC n'est disponible que sur macOS pour l'instant."
        params = parameters or {}
        action = str(params.get("action") or "status").strip().lower()
        if not _installed():
            return "VLC n'est pas installé sur ce Mac."
        if action in ("open", "ouvrir", "lire"):
            source = str(params.get("source") or params.get("path")
                         or params.get("url") or params.get("query") or "")
            return _open(source, player)
        return _control(action, params)
    except Exception as e:                                   # noqa: BLE001
        print(f"[vlc_control] {e!r}")
        return f"Le pilotage de VLC a échoué : {e}"
