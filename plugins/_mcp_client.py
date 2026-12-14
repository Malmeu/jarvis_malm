"""plugins/_mcp_client.py — a small Model Context Protocol client.

Helper for plugins/mcp_connectors.py (the leading underscore keeps the plugin
loader from treating it as a plugin). No new dependency: HTTP goes through
httpx, which the app already uses; local servers are plain child processes.

Two transports, the two the MCP specification defines:

    HTTP   — "Streamable HTTP". Every message is a POST of one JSON-RPC
             object; the answer is JSON or a short SSE stream. A session id
             (Mcp-Session-Id) is kept when the server hands one out. Ringover,
             Zapier, Pipedream and most hosted servers work this way.
    stdio  — a local program (npx …, uvx …, python …) started once and kept
             running; one JSON object per line on stdin / stdout. Its stderr
             goes to logs/mcp_<name>.log, never to nowhere.

Servers are described the way Claude Desktop and Cursor describe them, so a
block copied from any MCP server's README works as is:

    {"mcpServers": {
        "ringover": {"url": "https://public-api.ringover.com/mcp",
                     "headers": {"Authorization": "<key>"}},
        "files":    {"command": "npx",
                     "args": ["-y", "@modelcontextprotocol/server-filesystem", "/Users/me"]}
    }}
"""
from __future__ import annotations

import json
import os
import queue
import subprocess
import threading
import time
from pathlib import Path

PROTOCOL_VERSION = "2025-06-18"
CLIENT_INFO = {"name": "jarvis", "version": "1.0"}
_BASE = Path(__file__).resolve().parent.parent
LOG_DIR = _BASE / "logs"


class McpError(Exception):
    pass


def _rpc_body(method: str, params, msg_id):
    body = {"jsonrpc": "2.0", "method": method}
    if params is not None:
        body["params"] = params
    if msg_id is not None:
        body["id"] = msg_id
    return body


def _unwrap(msg: dict):
    if not isinstance(msg, dict):
        raise McpError("réponse illisible du serveur")
    if msg.get("error"):
        err = msg["error"]
        raise McpError(str(err.get("message") if isinstance(err, dict) else err))
    return msg.get("result") or {}


# ── HTTP ─────────────────────────────────────────────────────────────────────

class HttpServer:
    def __init__(self, name: str, url: str, headers: dict | None = None):
        self.name, self.url = name, url
        self.headers = {str(k): str(v) for k, v in (headers or {}).items()}
        self.session_id = ""
        self.protocol = PROTOCOL_VERSION
        self._id = 0
        self._lock = threading.Lock()
        self.started = False

    def _post(self, body: dict, timeout: float):
        import httpx
        h = {"Content-Type": "application/json",
             "Accept": "application/json, text/event-stream", **self.headers}
        if self.session_id:
            h["Mcp-Session-Id"] = self.session_id
            h["MCP-Protocol-Version"] = self.protocol
        try:
            from core import tls
            verify = tls.context()
        except Exception:
            verify = True
        r = httpx.post(self.url, json=body, headers=h, timeout=timeout, verify=verify)
        sid = r.headers.get("mcp-session-id")
        if sid:
            self.session_id = sid
        return r

    def rpc(self, method: str, params=None, timeout: float = 30.0):
        with self._lock:
            self._id += 1
            msg_id = self._id
        r = self._post(_rpc_body(method, params, msg_id), timeout)
        if r.status_code == 401:
            raise McpError("clé ou jeton refusé par le serveur (401)")
        if r.status_code == 403:
            raise McpError("accès refusé (403)")
        if r.status_code == 429:
            raise McpError("trop de requêtes, réessayez dans quelques secondes (429)")
        if r.status_code >= 400:
            raise McpError(f"HTTP {r.status_code} : {r.text[:200]}")
        if "text/event-stream" in r.headers.get("content-type", ""):
            for line in r.text.splitlines():
                if not line.startswith("data:"):
                    continue
                try:
                    msg = json.loads(line[5:].strip())
                except ValueError:
                    continue
                if isinstance(msg, dict) and msg.get("id") == msg_id:
                    return _unwrap(msg)
            raise McpError("aucune réponse dans le flux du serveur")
        try:
            return _unwrap(r.json())
        except ValueError:
            raise McpError(f"réponse non JSON : {r.text[:200]}") from None

    def notify(self, method: str, params=None) -> None:
        try:
            self._post(_rpc_body(method, params, None), 10.0)
        except Exception:
            pass       # stateless servers (Ringover) reject notifications; harmless

    def start(self) -> None:
        if self.started:
            return
        res = self.rpc("initialize", {"protocolVersion": PROTOCOL_VERSION,
                                      "capabilities": {}, "clientInfo": CLIENT_INFO},
                       timeout=20.0)
        self.protocol = str(res.get("protocolVersion") or PROTOCOL_VERSION)
        self.notify("notifications/initialized")
        self.started = True

    def close(self) -> None:
        self.started = False


# ── stdio ────────────────────────────────────────────────────────────────────

class StdioServer:
    def __init__(self, name: str, command: str, args=None, env=None, cwd=None):
        self.name, self.command = name, command
        self.args = [str(a) for a in (args or [])]
        self.env = {str(k): str(v) for k, v in (env or {}).items()}
        self.cwd = cwd
        self.proc: subprocess.Popen | None = None
        self._id = 0
        self._lock = threading.Lock()
        self._waiting: dict[int, queue.Queue] = {}
        self.started = False
        self._log_path = LOG_DIR / f"mcp_{''.join(c if c.isalnum() else '_' for c in name)}.log"

    def _reader(self, proc: subprocess.Popen) -> None:
        for line in proc.stdout:
            line = line.strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
            except ValueError:
                continue
            q = self._waiting.get(msg.get("id")) if isinstance(msg, dict) else None
            if q is not None:
                q.put(msg)

    def _spawn(self) -> None:
        LOG_DIR.mkdir(exist_ok=True)
        log = open(self._log_path, "a", encoding="utf-8")
        log.write(f"\n--- {time.strftime('%Y-%m-%d %H:%M:%S')} start: "
                  f"{self.command} {' '.join(self.args)}\n")
        log.flush()
        env = {**os.environ, **self.env}
        try:
            self.proc = subprocess.Popen(
                [self.command, *self.args], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=log, text=True, encoding="utf-8", bufsize=1, env=env, cwd=self.cwd)
        except FileNotFoundError:
            raise McpError(f"commande introuvable : {self.command}") from None
        threading.Thread(target=self._reader, args=(self.proc,), daemon=True,
                         name=f"mcp-{self.name}").start()

    def _send(self, body: dict) -> None:
        if self.proc is None or self.proc.poll() is not None:
            raise McpError(f"le serveur {self.name} s'est arrêté (voir {self._log_path.name})")
        self.proc.stdin.write(json.dumps(body) + "\n")
        self.proc.stdin.flush()

    def rpc(self, method: str, params=None, timeout: float = 30.0):
        with self._lock:
            self._id += 1
            msg_id = self._id
            q: queue.Queue = queue.Queue()
            self._waiting[msg_id] = q
        try:
            self._send(_rpc_body(method, params, msg_id))
            try:
                msg = q.get(timeout=timeout)
            except queue.Empty:
                raise McpError(f"pas de réponse de {self.name} en {int(timeout)} s") from None
            return _unwrap(msg)
        finally:
            self._waiting.pop(msg_id, None)

    def notify(self, method: str, params=None) -> None:
        try:
            self._send(_rpc_body(method, params, None))
        except Exception:
            pass

    def start(self) -> None:
        if self.started and self.proc and self.proc.poll() is None:
            return
        self._spawn()
        # npx / uvx may download the server the first time: allow it a minute
        res = self.rpc("initialize", {"protocolVersion": PROTOCOL_VERSION,
                                      "capabilities": {}, "clientInfo": CLIENT_INFO},
                       timeout=60.0)
        self.protocol = str(res.get("protocolVersion") or PROTOCOL_VERSION)
        self.notify("notifications/initialized")
        self.started = True

    def close(self) -> None:
        self.started = False
        if self.proc and self.proc.poll() is None:
            try:
                self.proc.terminate()
                self.proc.wait(timeout=3)
            except Exception:
                try:
                    self.proc.kill()
                except Exception:
                    pass


def make_server(name: str, spec: dict):
    """A server object from one entry of an `mcpServers` block."""
    if not isinstance(spec, dict):
        raise McpError(f"configuration invalide pour {name}")
    if spec.get("url"):
        return HttpServer(name, str(spec["url"]), spec.get("headers"))
    if spec.get("command"):
        return StdioServer(name, str(spec["command"]), spec.get("args"),
                           spec.get("env"), spec.get("cwd"))
    raise McpError(f"{name} : il faut 'url' (HTTP) ou 'command' (programme local)")


# ── helpers on top of a started server ──────────────────────────────────────

def list_tools(server) -> list[dict]:
    server.start()
    tools, cursor = [], None
    for _ in range(20):
        res = server.rpc("tools/list", {"cursor": cursor} if cursor else {})
        tools.extend(res.get("tools") or [])
        cursor = res.get("nextCursor")
        if not cursor:
            break
    return tools


def call_tool(server, name: str, arguments: dict, timeout: float = 30.0) -> tuple[bool, str]:
    """(ok, text) — the tool's own text content, joined."""
    server.start()
    res = server.rpc("tools/call", {"name": name, "arguments": arguments or {}},
                     timeout=timeout)
    parts = []
    for item in res.get("content") or []:
        if not isinstance(item, dict):
            continue
        if item.get("type") == "text":
            parts.append(str(item.get("text", "")))
        elif item.get("type") == "resource":
            r = item.get("resource") or {}
            parts.append(str(r.get("text") or r.get("uri") or ""))
        else:
            parts.append(f"[{item.get('type')}]")
    if not parts and res.get("structuredContent") is not None:
        parts.append(json.dumps(res["structuredContent"], ensure_ascii=False))
    return (not res.get("isError"), "\n".join(p for p in parts if p).strip())
