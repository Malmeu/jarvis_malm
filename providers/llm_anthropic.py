"""
Claude (Anthropic) as a language model — for the conversation, the background
requests, or both.

WHERE IT PLUGS IN
    Like every LLM provider here it receives the conversation in the OpenAI
    shape the rest of the app already builds (system / user / assistant /
    tool messages, `tools` as OpenAI functions) and answers with
    {"text": ...} chunks and FunctionCall objects. The translation to Claude's
    Messages API lives in this file and nowhere else, so the pipeline engine,
    core/gemini.py's ladder and the settings panel need no Claude-specific code.

    ⚙ → ENGINE & PROVIDERS:
      • as the SIDE-CALL provider: background work (agents, summaries, JSON
        answers) goes to Claude while Gemini Live keeps the voice;
      • as the LLM of the LOCAL ENGINE: Claude holds the conversation itself,
        with Whisper hearing and Piper / ElevenLabs / the system voice speaking.

THE SDK
    The official `anthropic` package, imported only when this provider is
    built. It is not installed with the app: the panel's INSTALL button adds it
    the first time Claude is chosen, the same way faster-whisper and piper-tts
    arrive. An install that never picks Claude never downloads it.

THINKING
    Current Claude models always think before answering; `effort` sets how
    much. A spoken turn wants the first word quickly, so the default here is
    "low"; background work can use more (MORE → Effort).

    Thinking blocks are not carried into later requests. The pipeline trims old
    turns from the front of the history to stay inside its budget, and a
    thinking block is only valid with the exact history that produced it — so
    replaying them would break as soon as the first trim happened. Sending none
    at all is always valid; the model simply does not see its earlier
    reasoning, only its earlier words and tool calls.

REFUSALS
    The request opts into Anthropic's server-side fallback ("default" mode):
    when a safety classifier declines, the API re-runs the request on a model
    that can answer, inside the same call. A request that is still refused
    ends with an explanation rather than silence.
"""
from __future__ import annotations

import base64
import json
from importlib.util import find_spec
from typing import Any, AsyncIterator

from .base import DEFAULT_CAPS, Field, FunctionCall

MODELS = ("claude-opus-5-5", "claude-sonnet-5-5", "claude-haiku-5-5", "claude-fable-5-2")
DEFAULT_MODEL = "claude-opus-5-5"
EFFORTS = ("low", "medium", "high", "xhigh", "max")
_BETAS = ["server-side-fallback-2026-07-01"]
_REFUSED = ("I can't help with that one.")


# ── OpenAI-shaped history -> Claude Messages API ────────────────────────────

def _image_block(url: str) -> dict | None:
    """An OpenAI image_url (a data URI here) as a Claude image block."""
    if not url.startswith("data:") or ";base64," not in url:
        return {"type": "image", "source": {"type": "url", "url": url}} if url.startswith("http") else None
    head, data = url[5:].split(";base64,", 1)
    return {"type": "image", "source": {"type": "base64", "media_type": head or "image/png",
                                        "data": data}}


def _content_blocks(content: Any) -> list[dict]:
    if content is None:
        return []
    if isinstance(content, str):
        return [{"type": "text", "text": content}] if content.strip() else []
    out = []
    for part in content:
        if not isinstance(part, dict):
            continue
        if part.get("type") == "text" and str(part.get("text") or "").strip():
            out.append({"type": "text", "text": part["text"]})
        elif part.get("type") == "image_url":
            url = (part.get("image_url") or {}).get("url", "")
            blk = _image_block(str(url))
            if blk:
                out.append(blk)
    return out


def _args_of(raw) -> dict:
    if isinstance(raw, dict):
        return raw
    try:
        val = json.loads(raw or "{}")
        return val if isinstance(val, dict) else {}
    except ValueError:
        return {}


def to_claude(messages: list[dict]) -> tuple[str, list[dict]]:
    """(system, messages) for the Messages API.

    Leading system messages become the top-level `system`; any later ones are
    folded into it too (the app sends at most one, first). Consecutive
    same-role turns are merged, tool results become user turns of
    `tool_result` blocks, and the conversation always starts with a user turn.
    """
    system_parts: list[str] = []
    out: list[dict] = []

    def push(role: str, blocks: list[dict]) -> None:
        if not blocks:
            return
        if out and out[-1]["role"] == role:
            out[-1]["content"].extend(blocks)
        else:
            out.append({"role": role, "content": list(blocks)})

    for m in messages or []:
        role = m.get("role")
        if role == "system":
            text = m.get("content")
            if isinstance(text, list):
                text = "\n".join(p.get("text", "") for p in text if isinstance(p, dict))
            if text:
                system_parts.append(str(text))
        elif role == "user":
            push("user", _content_blocks(m.get("content")))
        elif role == "assistant":
            blocks = _content_blocks(m.get("content"))
            for tc in m.get("tool_calls") or []:
                fn = tc.get("function") or {}
                blocks.append({"type": "tool_use", "id": str(tc.get("id") or fn.get("name")),
                               "name": str(fn.get("name") or ""),
                               "input": _args_of(fn.get("arguments"))})
            push("assistant", blocks)
        elif role == "tool":
            content = m.get("content")
            text = content if isinstance(content, str) else json.dumps(content, ensure_ascii=False)
            push("user", [{"type": "tool_result", "tool_use_id": str(m.get("tool_call_id") or ""),
                           "content": text or "(no output)"}])

    return "\n\n".join(system_parts), _pair_tools(out)


def _pair_tools(turns: list[dict]) -> list[dict]:
    """Keep only tool calls and results that answer each other.

    The API wants every tool_use answered by a tool_result in the very next
    turn, and every tool_result to answer one. A history trimmed from the front
    can start on an orphaned result, and a call cut off mid-round has none —
    those blocks are dropped one by one, never the whole turn around them."""
    for i, t in enumerate(turns):
        if t["role"] == "user":
            prev = turns[i - 1] if i > 0 and turns[i - 1]["role"] == "assistant" else None
            asked = {b["id"] for b in (prev or {}).get("content", []) if b.get("type") == "tool_use"}
            t["content"] = [b for b in t["content"]
                            if b.get("type") != "tool_result" or b.get("tool_use_id") in asked]
        else:
            nxt = turns[i + 1] if i + 1 < len(turns) and turns[i + 1]["role"] == "user" else None
            answered = {b.get("tool_use_id") for b in (nxt or {}).get("content", [])
                        if b.get("type") == "tool_result"}
            t["content"] = [b for b in t["content"]
                            if b.get("type") != "tool_use" or b.get("id") in answered]
    out: list[dict] = []
    for t in turns:
        if not t["content"]:
            continue
        if out and out[-1]["role"] == t["role"]:
            out[-1]["content"].extend(t["content"])
        else:
            out.append(t)
    while out and out[0]["role"] != "user":
        out.pop(0)
    return out


def tools_to_claude(tools: list[dict] | None) -> list[dict]:
    out = []
    for t in tools or []:
        fn = t.get("function") if t.get("type") == "function" else t
        if not isinstance(fn, dict) or not fn.get("name"):
            continue
        schema = fn.get("parameters") or {"type": "object", "properties": {}}
        out.append({"name": fn["name"], "description": str(fn.get("description") or "")[:4000],
                    "input_schema": schema})
    return out


def _calls_of(content) -> list[FunctionCall]:
    calls = []
    for b in content or []:
        if getattr(b, "type", None) == "tool_use":
            calls.append(FunctionCall(id=b.id, name=b.name,
                                      args=dict(b.input) if isinstance(b.input, dict) else {}))
    return calls


def _text_of(content) -> str:
    return "".join(b.text for b in content or [] if getattr(b, "type", None) == "text")


# ── the provider ────────────────────────────────────────────────────────────

class ClaudeLLM:
    def __init__(self, cfg: dict):
        import anthropic  # inside the factory path — never at module scope

        self._anthropic = anthropic
        self.key = (cfg.get("api_key") or "").strip()
        self.model = (cfg.get("model") or DEFAULT_MODEL).strip()
        effort = str(cfg.get("effort") or "low").strip().lower()
        self.effort = effort if effort in EFFORTS else "low"
        self.timeout = float(cfg.get("timeout") or 120.0)
        self.max_tokens = int(cfg.get("max_tokens") or 16000)
        self.caps = dict(DEFAULT_CAPS)
        self.caps.update({"tools": True, "tool_format": "openai", "vision": True})
        kw = {"timeout": self.timeout}
        if self.key:
            kw["api_key"] = self.key
        self._sync = anthropic.Anthropic(**kw)
        self._async = anthropic.AsyncAnthropic(**kw)

    def _params(self, messages: list[dict], tools: list[dict] | None) -> dict:
        system, msgs = to_claude(messages)
        if not msgs:
            msgs = [{"role": "user", "content": [{"type": "text", "text": "…"}]}]
        p: dict[str, Any] = {
            "model": self.model, "max_tokens": self.max_tokens, "messages": msgs,
            "output_config": {"effort": self.effort},
        }
        if "haiku" not in self.model:          # Haiku has no server-side fallback
            p.update(betas=_BETAS, fallbacks="default")
        if system:
            p["system"] = system
        ct = tools_to_claude(tools)
        if ct:
            p["tools"] = ct
        return p

    @staticmethod
    def _refusal_text(msg) -> str:
        det = getattr(msg, "stop_details", None)
        cat = getattr(det, "category", None) if det else None
        return _REFUSED + (f" ({cat})" if cat else "")

    # -- one-shot, synchronous: core/gemini.py's ladder ---------------------
    def complete(self, messages: list[dict], tools: list[dict] | None = None,
                 *, timeout: float | None = None,
                 temperature: float | None = None) -> tuple[str, list[FunctionCall]]:
        # `temperature` is accepted for the shared signature and not sent:
        # current Claude models reject sampling parameters.
        client = self._sync.with_options(timeout=timeout) if timeout else self._sync
        try:
            msg = client.beta.messages.create(**self._params(messages, tools))
        except Exception as e:
            raise RuntimeError(f"Claude: {_describe(e)}") from None
        if msg.stop_reason == "refusal":
            return self._refusal_text(msg), []
        return _text_of(msg.content), _calls_of(msg.content)

    # -- streaming, async: the pipeline engine ------------------------------
    async def chat(self, messages: list[dict], tools: list[dict] | None = None,
                   *, stream: bool = True,
                   temperature: float | None = None) -> AsyncIterator[dict]:
        params = self._params(messages, tools)
        if not stream:
            msg = await self._async.beta.messages.create(**params)
            if msg.stop_reason == "refusal":
                yield {"text": self._refusal_text(msg)}
                return
            text = _text_of(msg.content)
            if text:
                yield {"text": text}
            calls = _calls_of(msg.content)
            if calls:
                yield {"tool_calls": calls}
            return

        async with self._async.beta.messages.stream(**params) as s:
            async for chunk in s.text_stream:
                if chunk:
                    yield {"text": chunk}
            final = await s.get_final_message()
        if final.stop_reason == "refusal":
            yield {"text": " " + self._refusal_text(final)}
            return
        calls = _calls_of(final.content)
        if calls:
            yield {"tool_calls": calls}

    # -- panel helpers -------------------------------------------------------
    def models(self, timeout: float = 8.0) -> list[str]:
        """The Claude models this key can use, newest first; the built-in list
        when the key cannot be checked yet."""
        try:
            found = [m.id for m in self._sync.with_options(timeout=timeout).models.list()]
        except Exception:
            return list(MODELS)
        ordered = [m for m in MODELS if m in found]
        return ordered + [m for m in found if m not in ordered] or list(MODELS)

    def probe(self, check_vision: bool = True) -> tuple[bool, str]:
        if not self.key:
            return False, "Paste an Anthropic API key first (console.anthropic.com → API Keys)."
        try:
            text, _ = self.complete([{"role": "user", "content": "Reply with the single word: ready"}],
                                    timeout=40.0)
        except Exception as e:
            return False, str(e)
        return True, f"✓  {self.model} answered: {text.strip()[:40] or '(empty)'}"


def _describe(e: Exception) -> str:
    """A short, actionable reason from an SDK error."""
    a = None
    try:
        import anthropic as a
    except Exception:
        pass
    if a is not None:
        if isinstance(e, a.AuthenticationError):
            return "the API key was refused (401) — check it in the panel"
        if isinstance(e, a.PermissionDeniedError):
            return "this key is not allowed to use that model (403)"
        if isinstance(e, a.NotFoundError):
            return "model not found (404) — pick another in the panel"
        if isinstance(e, a.RateLimitError):
            return "rate limited (429) — try again in a moment"
        if isinstance(e, a.BadRequestError):
            return f"request rejected (400): {getattr(e, 'message', e)}"[:240]
        if isinstance(e, a.APIStatusError):
            return f"server error ({e.status_code})"
        if isinstance(e, a.APIConnectionError):
            return "cannot reach api.anthropic.com — check the connection"
    return f"{type(e).__name__}: {e}"[:240]


def _make(cfg: dict) -> ClaudeLLM:
    return ClaudeLLM(cfg)


PROVIDER = {
    "id": "anthropic",
    "kind": "llm",
    "label": "Claude (Anthropic)",
    "hint": "Claude Opus 5.5 · Sonnet 5.5 · Haiku 5.5 — needs an Anthropic API key",
    "requires": ("anthropic",),
    "install": "anthropic",
    "needs": (
        Field("api_key", "API key", kind="secret",
              hint="console.anthropic.com → API Keys"),
        Field("model", "Model", kind="choice", choices=MODELS, default=DEFAULT_MODEL,
              hint="Opus: best answers · Haiku: fastest and cheapest for the voice"),
        Field("effort", "Effort", kind="choice", choices=EFFORTS, default="low",
              required=False, advanced=True,
              hint="How much it thinks first. low = quickest first word"),
    ),
    "caps": {"tools": True, "tool_format": "openai", "vision": True},
    "factory": _make,
}


def available() -> bool:
    return all(find_spec(m) is not None for m in PROVIDER["requires"])
