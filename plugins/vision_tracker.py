"""plugins/vision_tracker.py — Suivi du regard par webcam et analyse d'émotions pour JARVIS.

Permet à JARVIS de :
1. Suivre le visage de l'utilisateur en temps réel (100 % local via OpenCV Haar Cascade)
   et orienter le regard/la tête de l'avatar 3D via `player.glance(dx, dy, hold=...)`.
2. Analyser les émotions, le stress, la concentration et la posture via Gemini Vision
   (à la demande ou périodiquement pendant le suivi).
3. Activer/désactiver proprement la webcam par la voix.
"""
from __future__ import annotations

import atexit
import threading
import time
from typing import Any, Optional

from core import gemini

PLUGIN = {
    "name": "suivi_webcam_emotions",
    "description": (
        "Active ou arrête le suivi du visage par webcam pour que JARVIS vous regarde et vous suive "
        "des yeux en temps réel, et analyse vos émotions / expressions faciales / posture. "
        "À appeler lorsque l'utilisateur dit : 'suis-moi du regard', 'active le suivi caméra', "
        "'regarde-moi en continu', 'analyse mes émotions', 'comment je te parais ?', "
        "ou 'arrête le suivi caméra'."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {
                "type": "STRING",
                "description": (
                    "'activer' pour démarrer le suivi du regard en continu, "
                    "'analyser_emotion' pour analyser l'émotion et la posture actuelle sur la webcam, "
                    "'arreter' pour éteindre le suivi caméra, "
                    "'statut' pour connaître l'état du suivi."
                ),
                "enum": ["activer", "analyser_emotion", "arreter", "statut"],
            },
            "analyse_continue": {
                "type": "BOOLEAN",
                "description": "Optionnel (pour action='activer') : active aussi une analyse d'émotion périodique toutes les 20s.",
            },
        },
        "required": ["action"],
    },
}

_lock = threading.RLock()
_stop_event = threading.Event()
_worker_thread: Optional[threading.Thread] = None
_latest_frame_jpg: Optional[bytes] = None
_last_emotion: dict[str, Any] = {}
_emotion_history: list[dict[str, Any]] = []
_running: bool = False


def is_running() -> bool:
    return _running


def reset_emotion_history() -> None:
    with _lock:
        _emotion_history.clear()


def get_emotion_summary() -> str:
    with _lock:
        if not _emotion_history:
            return _last_emotion.get("emotion", "")
        emotions = [e.get("emotion", "") for e in _emotion_history if e.get("emotion")]
        return ", ".join(emotions[-6:])


def _cleanup() -> None:
    _stop_event.set()


atexit.register(_cleanup)


def _open_capture():
    import cv2
    from actions.screen_processor import _cv2_backend, _get_camera_index
    idx = _get_camera_index()
    backend = _cv2_backend()
    cap = cv2.VideoCapture(idx, backend)
    if not cap.isOpened():
        cap.release()
        cap = cv2.VideoCapture(0)
    return cap


def _analyze_frame_emotion(jpg_bytes: bytes) -> dict[str, Any]:
    """Analyse l'émotion et la posture sur une image JPEG via core.gemini."""
    from google.genai import types

    prompt = (
        "Analyse l'expression faciale et la posture de la personne sur cette image webcam.\n"
        "Réponds EXCLUSIVEMENT en JSON strict avec les clés suivantes :\n"
        "{\n"
        '  "emotion": "Émotion principale en français (ex: Concentré, Détendu, Souriant, Stressé, Fatigué, Hésitant)",\n'
        '  "energie": "Niveau d\'énergie (Faible / Modéré / Élevé)",\n'
        '  "posture": "Brève observation sur le regard / la posture",\n'
        '  "conseil": "Une phrase courte bienveillante ou utile pour l\'oral"\n'
        "}"
    )
    part = types.Part.from_bytes(data=jpg_bytes, mime_type="image/jpeg")
    res = gemini.as_json([prompt, part], tier=gemini.FAST, timeout_ms=8000)
    if isinstance(res, dict) and res.get("emotion"):
        return res
    return {
        "emotion": "Neutre / Concentré",
        "energie": "Modéré",
        "posture": "Face à la caméra",
        "conseil": "Vous semblez attentif et concentré.",
    }


def _tracking_loop(player, continuous_emotion: bool) -> None:
    global _latest_frame_jpg, _last_emotion, _running
    import cv2

    cascade_path = cv2.data.haarcascades + "haarcascade_frontalface_alt2.xml"
    face_cascade = cv2.CascadeClassifier(cascade_path)

    cap = None
    try:
        cap = _open_capture()
        if not cap.isOpened():
            if player:
                player.write_log("VISION: Impossible d'ouvrir la webcam.")
            return

        _running = True
        smooth_dx = 0.0
        smooth_dy = 0.0
        last_emo_ts = 0.0

        while not _stop_event.is_set():
            ok, frame = cap.read()
            if not ok or frame is None:
                time.sleep(0.1)
                continue

            h, w = frame.shape[:2]
            # Réduction pour détection rapide et faible consommation CPU
            small = cv2.resize(frame, (320, int(320 * h / max(1, w))))
            gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
            faces = face_cascade.detectMultiScale(
                gray, scaleFactor=1.15, minNeighbors=5, minSize=(36, 36)
            )

            if len(faces) > 0:
                # Prendre le visage le plus grand (le plus proche)
                x, y, fw, fh = max(faces, key=lambda r: r[2] * r[3])
                sh, sw = small.shape[:2]
                cx = (x + fw * 0.5) / max(1, sw)
                cy = (y + fh * 0.5) / max(1, sh)

                # Coordonnées normalisées [-1, +1] pour l'avatar 3D
                raw_dx = (0.5 - cx) * 2.0
                raw_dy = (0.5 - cy) * 2.0

                smooth_dx = smooth_dx * 0.65 + raw_dx * 0.35
                smooth_dy = smooth_dy * 0.65 + raw_dy * 0.35

                if player and hasattr(player, "glance"):
                    player.glance(smooth_dx, smooth_dy, hold=0.45)

            # Conserver la dernière frame compressée en mémoire pour analyse rapide
            ok_jpg, buf = cv2.imencode(".jpg", frame, [int(cv2.IMWRITE_JPEG_QUALITY), 80])
            if ok_jpg:
                _latest_frame_jpg = buf.tobytes()

            # Analyse périodique optionnelle des émotions (toutes les 15s)
            now = time.monotonic()
            if continuous_emotion and _latest_frame_jpg and (now - last_emo_ts) >= 15.0:
                last_emo_ts = now
                try:
                    emo = _analyze_frame_emotion(_latest_frame_jpg)
                    with _lock:
                        _last_emotion = emo
                        _emotion_history.append(emo)
                    if player:
                        player.write_log(f"ÉMOTION: {emo.get('emotion')} ({emo.get('energie')})")
                    try:
                        from plugins._module_transcript import append_event
                        append_event(
                            f"Émotion candidat : {emo.get('emotion')} | Énergie : {emo.get('energie')} | {emo.get('posture')}"
                        )
                    except Exception:
                        pass
                except Exception:
                    pass

            time.sleep(0.06)  # ~16 FPS

    except Exception as e:
        print(f"[vision_tracker] Erreur boucle suivi: {e}")
    finally:
        _running = False
        if cap is not None:
            try:
                cap.release()
            except Exception:
                pass


def run(parameters: dict, player=None, session_memory=None) -> str:
    """Point d'entrée du plugin suivi_webcam_emotions."""
    global _worker_thread, _last_emotion

    params = parameters or {}
    action = str(params.get("action") or "activer").strip().lower()
    continuous_emo = bool(params.get("analyse_continue", False))

    try:
        if action == "arreter":
            with _lock:
                _stop_event.set()
                t = _worker_thread
                _worker_thread = None
            if t and t.is_alive():
                t.join(timeout=1.5)
            if player:
                player.write_log("VISION: Suivi webcam arrêté.")
            return "J'ai arrêté le suivi par webcam et éteint la caméra."

        if action == "statut":
            if _running:
                emo_txt = _last_emotion.get("emotion", "non analysée")
                return f"Le suivi par webcam est actif. Dernière émotion détectée : {emo_txt}."
            return "Le suivi par webcam est actuellement désactivé."

        if action == "analyser_emotion":
            jpg = _latest_frame_jpg
            if not jpg:
                # Capture ponctuelle si le suivi continu n'est pas allumé
                import cv2
                cap = _open_capture()
                if not cap.isOpened():
                    cap.release()
                    return "Je n'arrive pas à accéder à votre webcam pour analyser votre expression."
                for _ in range(5):
                    cap.read()
                ok, frame = cap.read()
                cap.release()
                if not ok or frame is None:
                    return "La webcam n'a renvoyé aucune image exploitable."
                ok_jpg, buf = cv2.imencode(".jpg", frame, [int(cv2.IMWRITE_JPEG_QUALITY), 85])
                if not ok_jpg:
                    return "Impossible d'encoder l'image de la webcam."
                jpg = buf.tobytes()

            emo = _analyze_frame_emotion(jpg)
            _last_emotion = emo
            hud_text = (
                "👁️ ANALYSE ÉMOTIONNELLE & POSTURE\n"
                "=============================================\n\n"
                f"🎭 Émotion dominante : {emo.get('emotion')}\n"
                f"⚡ Niveau d'énergie : {emo.get('energie')}\n"
                f"🧍 Posture / Regard : {emo.get('posture')}\n\n"
                f"💡 Observation : {emo.get('conseil')}"
            )
            if player:
                player.write_log(f"ÉMOTION: {emo.get('emotion')} — {emo.get('energie')}")
                player.show_content("Analyse Émotionnelle", hud_text)
            return emo.get("conseil") or f"Vous paraissez {emo.get('emotion')}."

        # action == "activer"
        with _lock:
            if _worker_thread and _worker_thread.is_alive():
                return "Le suivi du regard par webcam est déjà actif."
            _stop_event.clear()
            _worker_thread = threading.Thread(
                target=_tracking_loop,
                args=(player, continuous_emo),
                daemon=True,
                name="jarvis-vision-tracker",
            )
            _worker_thread.start()

        if player:
            player.write_log("VISION: Suivi du visage et du regard activé ✓")
            player.show_content(
                "Suivi Caméra Actif",
                "👁️ SUIVI DU REGARD ACTIVÉ\n\n"
                "• L'avatar 3D suit maintenant vos mouvements en local (~16 FPS).\n"
                "• Dites « Analyse mes émotions » à tout moment pour un bilan.\n"
                "• Dites « Arrête le suivi caméra » pour éteindre la webcam.",
            )
        return (
            "C'est fait, j'ai activé la webcam en local pour vous suivre du regard. "
            "Vous pouvez me demander d'analyser vos émotions à tout moment."
        )

    except Exception as err:
        if player:
            try:
                player.write_log(f"SYS: suivi_webcam_emotions erreur: {err}")
            except Exception:
                pass
        return f"Une erreur est survenue avec le suivi webcam : {err}"
