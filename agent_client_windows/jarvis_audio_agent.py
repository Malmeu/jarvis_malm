"""jarvis_audio_agent.py — Client léger Windows pour l'écoute temps réel JARVIS.

Capture simultanément sur le PC de l'agent Windows :
1. Le microphone de l'agent (sa voix).
2. Le son système / casque via WASAPI Loopback (la voix du prospect sur Ringover).

Mixe les deux en PCM 16 kHz mono (int16) et les diffuse en direct via WebSocket
vers le Mac exécutant JARVIS (`/ws/agent-audio`).
"""
from __future__ import annotations

import asyncio
import configparser
import sys
import threading
import time
from pathlib import Path

import numpy as np
import websockets

TARGET_SR = 16000
CHUNK_FRAMES = 1024


def load_config() -> tuple[str, str, int]:
    cfg_path = Path(__file__).resolve().parent / "config.ini"
    cp = configparser.ConfigParser()
    if cfg_path.exists():
        cp.read(cfg_path, encoding="utf-8")
    agent = cp.get("jarvis", "agent", fallback="").strip()
    host = cp.get("jarvis", "mac_ip", fallback="").strip()
    port = cp.getint("jarvis", "mac_port", fallback=8000)

    if not agent:
        agent = input("Prénom / Nom de l'agent (ex: Marie) : ").strip() or "Agent"
    if not host:
        host = input("Adresse IP du Mac JARVIS (ex: 192.168.100.146) : ").strip()

    cp["jarvis"] = {"agent": agent, "mac_ip": host, "mac_port": str(port)}
    with cfg_path.open("w", encoding="utf-8") as f:
        cp.write(f)
    return agent, host, port


def resample_to_16k(pcm_int16: np.ndarray, src_sr: int, channels: int) -> np.ndarray:
    if channels > 1:
        pcm_int16 = pcm_int16.reshape(-1, channels).mean(axis=1)
    else:
        pcm_int16 = pcm_int16.astype(np.float32)

    if src_sr == TARGET_SR or pcm_int16.size == 0:
        return pcm_int16.astype(np.float32)

    n_out = max(1, int(pcm_int16.size * TARGET_SR / src_sr))
    x_old = np.linspace(0.0, 1.0, pcm_int16.size, endpoint=False)
    x_new = np.linspace(0.0, 1.0, n_out, endpoint=False)
    return np.interp(x_new, x_old, pcm_int16.astype(np.float32))


class AudioMixer:
    def __init__(self):
        self._lock = threading.Lock()
        self._mic_buf: list[np.ndarray] = []
        self._spk_buf: list[np.ndarray] = []

    def push_mic(self, arr: np.ndarray) -> None:
        with self._lock:
            self._mic_buf.append(arr)
            if len(self._mic_buf) > 50:
                self._mic_buf.pop(0)

    def push_spk(self, arr: np.ndarray) -> None:
        with self._lock:
            self._spk_buf.append(arr)
            if len(self._spk_buf) > 50:
                self._spk_buf.pop(0)

    def pop_mixed_bytes(self) -> bytes:
        with self._lock:
            if not self._mic_buf and not self._spk_buf:
                return b""
            mic = np.concatenate(self._mic_buf) if self._mic_buf else np.zeros(0, dtype=np.float32)
            spk = np.concatenate(self._spk_buf) if self._spk_buf else np.zeros(0, dtype=np.float32)
            self._mic_buf.clear()
            self._spk_buf.clear()

        n = max(mic.size, spk.size)
        if n == 0:
            return b""
        if mic.size < n:
            mic = np.pad(mic, (0, n - mic.size))
        if spk.size < n:
            spk = np.pad(spk, (0, n - spk.size))

        mixed = np.clip(mic * 0.8 + spk * 0.8, -32768, 32767).astype(np.int16)
        return mixed.tobytes()


def start_windows_capture(mixer: AudioMixer):
    import pyaudiowpatch as pyaudio

    p = pyaudio.PyAudio()
    streams = []

    # 1. Microphone par défaut
    try:
        mic_info = p.get_default_input_device_info()
        mic_sr = int(mic_info["defaultSampleRate"])
        mic_ch = min(2, int(mic_info["maxInputChannels"]))

        def _mic_cb(in_data, frame_count, time_info, status):
            arr = np.frombuffer(in_data, dtype=np.int16)
            mixer.push_mic(resample_to_16k(arr, mic_sr, mic_ch))
            return (None, pyaudio.paContinue)

        s_mic = p.open(
            format=pyaudio.paInt16,
            channels=mic_ch,
            rate=mic_sr,
            input=True,
            input_device_index=int(mic_info["index"]),
            frames_per_buffer=CHUNK_FRAMES,
            stream_callback=_mic_cb,
        )
        s_mic.start_stream()
        streams.append(s_mic)
        print(f"[Micro] OK : {mic_info['name']} ({mic_sr} Hz)")
    except Exception as e:
        print(f"[Micro] Erreur : {e}")

    # 2. Sortie casque / haut-parleur en WASAPI Loopback (voix du prospect)
    try:
        wasapi_info = p.get_host_api_info_by_type(pyaudio.paWASAPI)
        default_speakers = p.get_device_info_by_index(wasapi_info["defaultOutputDevice"])
        if not default_speakers.get("isLoopbackDevice", False):
            for loopback in p.get_loopback_device_info_generator():
                if default_speakers["name"] in loopback["name"]:
                    default_speakers = loopback
                    break

        spk_sr = int(default_speakers["defaultSampleRate"])
        spk_ch = min(2, int(default_speakers["maxInputChannels"]))

        def _spk_cb(in_data, frame_count, time_info, status):
            arr = np.frombuffer(in_data, dtype=np.int16)
            mixer.push_spk(resample_to_16k(arr, spk_sr, spk_ch))
            return (None, pyaudio.paContinue)

        s_spk = p.open(
            format=pyaudio.paInt16,
            channels=spk_ch,
            rate=spk_sr,
            input=True,
            input_device_index=int(default_speakers["index"]),
            frames_per_buffer=CHUNK_FRAMES,
            stream_callback=_spk_cb,
        )
        s_spk.start_stream()
        streams.append(s_spk)
        print(f"[Casque Loopback] OK : {default_speakers['name']} ({spk_sr} Hz)")
    except Exception as e:
        print(f"[Casque Loopback] Avertissement : {e}")

    return p, streams


async def stream_loop(agent: str, host: str, port: int, mixer: AudioMixer) -> None:
    ports_to_try = [port] + [p for p in (8000, 8001, 8002) if p != port]
    idx = 0
    while True:
        cur_port = ports_to_try[idx % len(ports_to_try)]
        url = f"ws://{host}:{cur_port}/ws/agent-audio?agent={agent}"
        try:
            print(f"[Connexion] Tentative vers {url} ...")
            async with websockets.connect(url, ping_interval=20, ping_timeout=20) as ws:
                print(f"[Connecté] Streaming audio actif pour l'agent '{agent}' !")
                while True:
                    data = mixer.pop_mixed_bytes()
                    if data:
                        await ws.send(data)
                    await asyncio.sleep(0.05)
        except Exception as e:
            print(f"[Reconnexion] {e} — essai port suivant dans 2s...")
            idx += 1
            await asyncio.sleep(2)


def main() -> None:
    print("=== Client Audio JARVIS (Windows) ===")
    agent, host, port = load_config()
    mixer = AudioMixer()
    p, streams = start_windows_capture(mixer)
    try:
        asyncio.run(stream_loop(agent, host, port, mixer))
    except KeyboardInterrupt:
        print("\nArrêt demandé.")
    finally:
        for s in streams:
            try:
                s.stop_stream()
                s.close()
            except Exception:
                pass
        p.terminate()


if __name__ == "__main__":
    main()
