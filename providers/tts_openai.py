"""
OpenAI & Compatible TTS — voix neurales naturelles en streaming PCM 24 kHz.

Fonctionne avec :
- L'API OpenAI (`gpt-4o-mini-tts`, `tts-1`, `tts-1-hd`) — voix très naturelles
  et multilingues (`onyx`, `ash`, `echo`, `nova`, `coral`, `alloy`, etc.).
- Tout serveur local compatible `/v1/audio/speech` (ex: Kokoro-FastAPI sur
  `http://localhost:8880/v1`, sans clé API payante).

Sortie audio : PCM 24 kHz mono 16-bit (`response_format="pcm"`), directement
compatible avec `providers.audio.SPEAKER_RATE` sans décodage MP3.
"""
from __future__ import annotations

from importlib.util import find_spec
from typing import AsyncIterator

from .base import Field

DEFAULT_URL = "https://api.openai.com/v1"
MODELS = ("gpt-4o-mini-tts", "tts-1", "tts-1-hd")
VOICES = (
    "onyx",
    "ash",
    "echo",
    "alloy",
    "ballad",
    "coral",
    "fable",
    "nova",
    "sage",
    "shimmer",
)


class OpenAITTS:
    def __init__(self, cfg: dict):
        self.base_url = (cfg.get("base_url") or DEFAULT_URL).strip().rstrip("/")
        self.key = (cfg.get("api_key") or "").strip()
        self.model = (cfg.get("model") or "gpt-4o-mini-tts").strip()
        self.voice = (cfg.get("voice") or "onyx").strip()
        self.instructions = (cfg.get("instructions") or "").strip()
        try:
            self.speed = max(0.5, min(2.0, float(cfg.get("speed") or 1.0)))
        except (TypeError, ValueError):
            self.speed = 1.0

    def _headers(self) -> dict:
        h = {"Content-Type": "application/json"}
        if self.key:
            h["Authorization"] = f"Bearer {self.key}"
        return h

    def _payload(self, text: str) -> dict:
        body: dict = {
            "model": self.model,
            "input": text,
            "voice": self.voice,
            "response_format": "pcm",
            "speed": self.speed,
        }
        if self.instructions and self.model == "gpt-4o-mini-tts":
            body["instructions"] = self.instructions
        return body

    async def speak(self, text: str, voice: str = "") -> AsyncIterator[bytes]:
        import httpx

        if voice:
            self.voice = voice
        text = (text or "").strip()
        if not text:
            return
        if self.base_url == DEFAULT_URL and not self.key:
            raise RuntimeError("no OpenAI API key is set for OpenAI TTS")

        url = f"{self.base_url}/audio/speech"
        async with httpx.AsyncClient(timeout=60.0) as cl:
            async with cl.stream("POST", url, headers=self._headers(), json=self._payload(text)) as r:
                if r.status_code >= 400:
                    err_txt = (await r.aread()).decode("utf-8", "replace")[:200]
                    raise RuntimeError(f"OpenAI TTS {r.status_code}: {err_txt}")
                buf = bytearray()
                async for chunk in r.aiter_bytes():
                    if not chunk:
                        continue
                    buf.extend(chunk)
                    # Garantir un nombre pair d'octets (16-bit PCM)
                    even = len(buf) & ~1
                    if even:
                        yield bytes(buf[:even])
                        del buf[:even]

    def probe(self) -> tuple[bool, str]:
        import httpx

        if self.base_url == DEFAULT_URL and not self.key:
            return False, "No API key set (or set a local base_url like http://localhost:8880/v1)."
        try:
            with httpx.Client(timeout=8.0) as cl:
                r = cl.get(f"{self.base_url}/models", headers=self._headers())
                if r.status_code == 401:
                    return False, "The API key was refused."
                if r.status_code >= 500:
                    return False, f"Server error {r.status_code}."
        except Exception as e:
            return False, str(e)[:120]
        return True, f"Ready: {self.voice} ({self.model})"


def _make(cfg: dict) -> OpenAITTS:
    return OpenAITTS(cfg)


PROVIDER = {
    "id": "openai_tts",
    "kind": "tts",
    "label": "OpenAI / Compatible TTS",
    "hint": "Voix neurales naturelles (OpenAI gpt-4o-mini-tts / tts-1 ou serveur local Kokoro)",
    "requires": ("httpx",),
    "catalog": (
        {
            "id": "openai_tts",
            "label": "OpenAI TTS (Cloud)",
            "note": "voix neurales naturelles · PCM 24 kHz",
            "local": False,
            "values": {"base_url": DEFAULT_URL, "model": "gpt-4o-mini-tts", "voice": "onyx"},
        },
        {
            "id": "kokoro_local",
            "label": "Kokoro-FastAPI (Local)",
            "note": "local gratuit · http://localhost:8880/v1",
            "local": True,
            "values": {"base_url": "http://localhost:8880/v1", "model": "kokoro", "voice": "ff_siwis"},
        },
    ),
    "needs": (
        Field("api_key", "API key", kind="secret", required=False,
              hint="Clé OpenAI (laisser vide pour un serveur local Kokoro)"),
        Field("base_url", "Base URL", kind="text", default=DEFAULT_URL, required=False,
              hint="https://api.openai.com/v1 ou http://localhost:8880/v1"),
        Field("voice", "Voice", kind="choice", choices=VOICES, default="onyx",
              hint="onyx / ash / echo (masculin), nova / coral (féminin), ff_siwis (Kokoro FR)"),
        Field("model", "Model", kind="choice", choices=MODELS, default="gpt-4o-mini-tts",
              required=False),
        Field("speed", "Speed", kind="number", default=1.0, required=False,
              advanced=True, hint="0.5 à 2.0"),
        Field("instructions", "Style / Ton", kind="text", default="Voix calme, posée et naturelle en français, façon assistant JARVIS.",
              required=False, advanced=True, hint="Pour gpt-4o-mini-tts uniquement"),
    ),
    "caps": {"audio_out": True},
    "factory": _make,
}


def available() -> bool:
    return find_spec("httpx") is not None
