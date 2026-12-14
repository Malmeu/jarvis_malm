"""plugins/_audio_relay.py — Réception et écoute audio temps réel depuis les PC Windows.

Reçoit les flux audio PCM 16 kHz mono (micro agent + sortie casque prospect)
envoyés par les postes Windows sur `/ws/agent-audio` :
- Joue le flux de l'agent sélectionné sur le périphérique de sortie audio configuré
  dans JARVIS (au sample rate natif du Mac via callback + tampon circulaire).
- Transcrit périodiquement les échanges détectés et les pousse vers le HUD
  + `live_copilot` (Souffleur silencieux).
"""
from __future__ import annotations

import io
import threading
import time
import wave
from typing import Callable, Optional

import numpy as np

_lock = threading.RLock()
_play_lock = threading.Lock()
_agents: dict[str, dict] = {}         # agent_name -> {last_seen, bytes_rx}
_listening_agent: Optional[str] = None
_out_stream = None
_out_sr: int = 44100
_play_buf = bytearray()                # PCM int16 @ _out_sr prêt pour le callback
_speech_buf = bytearray()              # PCM int16 @ 16kHz pour transcription
_last_speech_ts: float = 0.0
_live_lines: list[str] = []
_on_transcript_cb: Optional[Callable[[str, str], None]] = None
_on_suggestion_cb: Optional[Callable[[str, str, str], None]] = None
_auto_suggest: bool = True
_suggest_module: str = "Illico"

_IN_SR = 16000
_RMS_THRESHOLD = 280.0


def set_transcript_callback(cb: Optional[Callable[[str, str], None]]) -> None:
    global _on_transcript_cb
    with _lock:
        _on_transcript_cb = cb


def set_suggestion_callback(cb: Optional[Callable[[str, str, str], None]]) -> None:
    global _on_suggestion_cb
    with _lock:
        _on_suggestion_cb = cb


def set_suggest_options(enabled: bool, module: str = "Illico") -> None:
    global _auto_suggest, _suggest_module
    with _lock:
        _auto_suggest = bool(enabled)
        if module:
            _suggest_module = module


def register_agent(agent: str) -> None:
    name = (agent or "").strip() or "Agent"
    with _lock:
        _agents[name] = {"last_seen": time.time(), "bytes_rx": _agents.get(name, {}).get("bytes_rx", 0)}


def unregister_agent(agent: str) -> None:
    name = (agent or "").strip()
    with _lock:
        _agents.pop(name, None)
        if _listening_agent == name:
            _stop_stream_locked()


def list_connected_agents() -> list[str]:
    now = time.time()
    with _lock:
        stale = [k for k, v in _agents.items() if now - v.get("last_seen", 0) > 15.0]
        for k in stale:
            _agents.pop(k, None)
        return sorted(_agents.keys())


def get_listening_agent() -> Optional[str]:
    with _lock:
        return _listening_agent


def get_live_lines() -> list[str]:
    with _lock:
        return list(_live_lines[-30:])


def _stop_stream_locked() -> None:
    global _out_stream, _listening_agent
    _listening_agent = None
    _speech_buf.clear()
    with _play_lock:
        _play_buf.clear()
    if _out_stream is not None:
        try:
            _out_stream.stop()
            _out_stream.close()
        except Exception:
            pass
        _out_stream = None


def start_listening(agent: str) -> tuple[bool, str]:
    global _listening_agent, _out_stream, _out_sr
    import sounddevice as sd

    name = (agent or "").strip()
    if not name:
        return False, "Aucun agent sélectionné."

    # Utiliser la sortie système actuelle (device=None) pour basculer automatiquement
    # sur les écouteurs dès qu'ils sont branchés/connectés au Mac.
    dev_idx = None
    dev_label = "Sortie audio active du Mac"
    try:
        info = sd.query_devices(kind="output")
        target_sr = int(info.get("default_samplerate") or 44100)
        dev_label = str(info.get("name") or dev_label)
    except Exception:
        target_sr = 44100

    with _lock:
        _stop_stream_locked()
        _live_lines.clear()
        _out_sr = target_sr

        def _audio_cb(outdata, frames, time_info, status):
            # 2 canaux stéréo int16 = 4 octets par frame (compatible 100 % écouteurs Bluetooth/USB/Mac)
            need_bytes = frames * 4
            with _play_lock:
                avail = len(_play_buf)
                if avail >= need_bytes:
                    chunk = bytes(_play_buf[:need_bytes])
                    del _play_buf[:need_bytes]
                elif avail > 0:
                    chunk = bytes(_play_buf) + b"\x00" * (need_bytes - avail)
                    _play_buf.clear()
                else:
                    chunk = b"\x00" * need_bytes
            outdata[:] = chunk

        try:
            st = sd.RawOutputStream(
                samplerate=target_sr,
                channels=2,
                dtype="int16",
                device=dev_idx,
                blocksize=1024,
                callback=_audio_cb,
            )
            st.start()
            _out_stream = st
            _listening_agent = name
            return True, f"Écoute en direct démarrée pour {name} ({dev_label} @ {target_sr} Hz)."
        except Exception as e:
            _out_stream = None
            _listening_agent = None
            return False, f"Erreur ouverture audio Mac ({dev_label}) : {e}"


def stop_listening() -> None:
    with _lock:
        _stop_stream_locked()


def _transcribe_chunk(agent: str, pcm_bytes: bytes) -> None:
    """Transcrit un segment audio (16 kHz int16) et alimente HUD + Souffleur."""
    try:
        buf = io.BytesIO()
        with wave.open(buf, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(_IN_SR)
            wf.writeframes(pcm_bytes)
        wav_bytes = buf.getvalue()

        from core import gemini
        from google.genai import types
        part = types.Part.from_bytes(data=wav_bytes, mime_type="audio/wav")
        text = gemini.text(
            [
                "Transcris fidèlement et mot pour mot ce court extrait d'appel téléphonique en français "
                "(ne réponds que la transcription brute, rien d'autre). Si c'est du bruit ou incompréhensible, réponds vide.",
                part,
            ],
            tier=gemini.FAST,
            timeout_ms=6000,
        )
        text = (text or "").strip()
        if not text or len(text) < 4:
            return

        line = f"[{time.strftime('%H:%M:%S')}] {agent}: {text}"
        with _lock:
            _live_lines.append(line)
            if len(_live_lines) > 60:
                del _live_lines[:30]
            cb = _on_transcript_cb

        if cb:
            try:
                cb(agent, line)
            except Exception:
                pass

        try:
            from plugins import live_copilot
            with _lock:
                do_sugg = _auto_suggest or live_copilot.is_active()
                mod = _suggest_module if _auto_suggest else live_copilot.get_module()
                s_cb = _on_suggestion_cb
            if do_sugg and s_cb:
                live_copilot.suggest_for_text(text, module=mod, on_result=s_cb)
        except Exception:
            pass

    except Exception as e:
        print(f"[AudioRelay] Transcription error: {e}")


def push_audio(agent: str, pcm_bytes: bytes) -> None:
    """Appelé par le serveur WebSocket à chaque paquet PCM 16 kHz reçu d'un PC Windows."""
    global _last_speech_ts
    if not pcm_bytes:
        return
    name = (agent or "").strip() or "Agent"

    with _lock:
        info = _agents.setdefault(name, {"last_seen": 0.0, "bytes_rx": 0})
        info["last_seen"] = time.time()
        info["bytes_rx"] += len(pcm_bytes)

        if _listening_agent != name or _out_stream is None:
            return
        out_sr = _out_sr

    # Rééchantillonner 16 kHz -> out_sr natif + gain léger pour lecture claire
    try:
        arr = np.frombuffer(pcm_bytes, dtype=np.int16).astype(np.float32)
        if arr.size > 0:
            if out_sr != _IN_SR:
                n_out = max(1, int(arr.size * out_sr / _IN_SR))
                x_old = np.linspace(0.0, 1.0, arr.size, endpoint=False)
                x_new = np.linspace(0.0, 1.0, n_out, endpoint=False)
                out_arr = np.interp(x_new, x_old, arr) * 1.35
            else:
                out_arr = arr * 1.35
            mono_i16 = np.clip(out_arr, -32768, 32767).astype(np.int16)
            # Dupliquer en stéréo (L + R) pour les écouteurs
            stereo_i16 = np.repeat(mono_i16, 2)
            out_bytes = stereo_i16.tobytes()
            with _play_lock:
                _play_buf.extend(out_bytes)
                # Cap buffer à ~0.8s pour éviter toute dérive de latence
                max_bytes = out_sr * 4
                if len(_play_buf) > max_bytes:
                    del _play_buf[: len(_play_buf) - max_bytes // 2]
    except Exception:
        pass

    # Détection d'activité vocale pour transcription en direct
    try:
        rms = float(np.sqrt(np.mean(arr * arr))) if arr.size else 0.0
    except Exception:
        rms = 0.0

    with _lock:
        now = time.monotonic()
        if rms > _RMS_THRESHOLD:
            _last_speech_ts = now
            _speech_buf.extend(pcm_bytes)
        elif len(_speech_buf) > 0 and (now - _last_speech_ts) < 0.8:
            _speech_buf.extend(pcm_bytes)

        if len(_speech_buf) >= 128000 or (len(_speech_buf) >= 32000 and (now - _last_speech_ts) >= 0.8):
            chunk = bytes(_speech_buf)
            _speech_buf.clear()
            threading.Thread(
                target=_transcribe_chunk, args=(name, chunk), daemon=True, name="relay-stt"
            ).start()
