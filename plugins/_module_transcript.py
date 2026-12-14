"""plugins/_module_transcript.py — Enregistrement automatique sur le Bureau.

À chaque activation d'un module (GRAAD, Secure_Academy, Illico), crée un dossier
sur le Bureau (`~/Desktop/<Module>_YYYY-MM-DD_HHhMM/`) contenant :
- `transcription.md` : mis à jour en temps réel avec chaque échange vocal.
- `audio_simulation.wav` (pour les simulations d'appel) : enregistrement audio
  16 kHz mono combinant la voix du candidat et celle de JARVIS.
"""
from __future__ import annotations

import atexit
import threading
import wave
from datetime import datetime
from pathlib import Path
from typing import Optional

import numpy as np

_lock = threading.RLock()
_active_module: str = ""
_active_dir: Optional[Path] = None
_active_file: Optional[Path] = None
_wav_file: Optional[wave.Wave_write] = None

_TARGET_SR = 16000


def _desktop_dir() -> Path:
    return Path.home() / "Desktop"


def _sanitize_name(name: str) -> str:
    cleaned = "".join(c if (c.isalnum() or c in "-_") else "_" for c in name.strip())
    while "__" in cleaned:
        cleaned = cleaned.replace("__", "_")
    return cleaned.strip("_") or "Module"


def _close_wav_locked() -> None:
    global _wav_file
    if _wav_file is not None:
        try:
            _wav_file.close()
        except Exception:
            pass
        _wav_file = None


atexit.register(_close_wav_locked)


def close_audio() -> None:
    with _lock:
        _close_wav_locked()


def start_module_session(module_name: str, initial_note: str = "", record_audio: bool = False) -> Path:
    """Crée un nouveau dossier sur le Bureau pour ce module et démarre la transcription."""
    global _active_module, _active_dir, _active_file, _wav_file

    with _lock:
        _close_wav_locked()

        now = datetime.now()
        safe_mod = _sanitize_name(module_name)
        stamp = now.strftime("%Y-%m-%d_%Hh%M")

        desktop = _desktop_dir()
        desktop.mkdir(parents=True, exist_ok=True)

        folder = desktop / f"{safe_mod}_{stamp}"
        if folder.exists():
            folder = desktop / f"{safe_mod}_{now.strftime('%Y-%m-%d_%Hh%M%S')}"
        folder.mkdir(parents=True, exist_ok=True)

        transcript_file = folder / "transcription.md"
        header = [
            f"# Transcription — Module {module_name}",
            f"- **Date** : {now.strftime('%d/%m/%Y')}",
            f"- **Heure d'activation** : {now.strftime('%H:%M:%S')}",
        ]
        if initial_note:
            header.append(f"- **Contexte** : {initial_note}")
        if record_audio:
            header.append("- **Audio** : `audio_simulation.wav` (16 kHz mono)")
        header.extend(["", "---", ""])

        transcript_file.write_text("\n".join(header), encoding="utf-8")

        if record_audio:
            try:
                wav_path = folder / "audio_simulation.wav"
                wf = wave.open(str(wav_path), "wb")
                wf.setnchannels(1)
                wf.setsampwidth(2)  # int16
                wf.setframerate(_TARGET_SR)
                _wav_file = wf
            except Exception as e:
                print(f"[Transcript] Erreur init WAV: {e}")
                _wav_file = None

        _active_module = module_name
        _active_dir = folder
        _active_file = transcript_file
        return folder


def ensure_module_session(module_name: str, initial_note: str = "") -> Path:
    """Démarre une session si ce module n'est pas déjà celui en cours d'enregistrement."""
    with _lock:
        if _active_file is not None and _active_module == module_name and _active_file.exists():
            return _active_dir  # type: ignore[return-value]
        return start_module_session(module_name, initial_note=initial_note, record_audio=False)


def append_audio_mic(pcm_16k: bytes) -> None:
    """Enregistre un bloc audio du microphone (16 kHz int16 mono) si une simulation tourne."""
    if _wav_file is None or not pcm_16k:
        return
    with _lock:
        if _wav_file is None:
            return
        try:
            _wav_file.writeframes(pcm_16k)
        except Exception:
            pass


def append_audio_jarvis(pcm_24k: bytes) -> None:
    """Rééchantillonne (24 kHz -> 16 kHz) et enregistre la voix de JARVIS."""
    if _wav_file is None or not pcm_24k:
        return
    with _lock:
        if _wav_file is None:
            return
        try:
            samples = np.frombuffer(pcm_24k, dtype=np.int16)
            n_in = len(samples)
            if n_in == 0:
                return
            n_out = max(1, int(n_in * _TARGET_SR / 24000))
            x_old = np.linspace(0.0, 1.0, n_in, endpoint=False)
            x_new = np.linspace(0.0, 1.0, n_out, endpoint=False)
            resampled = np.interp(x_new, x_old, samples.astype(np.float32))
            _wav_file.writeframes(np.clip(resampled, -32768, 32767).astype(np.int16).tobytes())
        except Exception:
            pass


def append_turn(speaker: str, text: str) -> None:
    """Ajoute un tour de parole horodaté dans la transcription active."""
    msg = str(text or "").strip()
    if not msg:
        return
    with _lock:
        if _active_file is None:
            return
        try:
            ts = datetime.now().strftime("%H:%M:%S")
            line = f"[{ts}] **{speaker}** : {msg}\n\n"
            with _active_file.open("a", encoding="utf-8") as f:
                f.write(line)
        except Exception as e:
            print(f"[Transcript] Erreur écriture tour: {e}")


def append_event(event_text: str) -> None:
    """Ajoute une note d'événement (script affiché, fiche chargée, etc.)."""
    msg = str(event_text or "").strip()
    if not msg:
        return
    with _lock:
        if _active_file is None:
            return
        try:
            ts = datetime.now().strftime("%H:%M:%S")
            line = f"[{ts}] _[{msg}]_\n\n"
            with _active_file.open("a", encoding="utf-8") as f:
                f.write(line)
        except Exception as e:
            print(f"[Transcript] Erreur écriture événement: {e}")


def get_active_folder() -> Optional[Path]:
    with _lock:
        return _active_dir
