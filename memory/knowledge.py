"""memory/knowledge.py — the knowledge base: documents JARVIS can search (RAG).

The existing memory (memory_manager.py) holds short FACTS about the user. This
holds DOCUMENTS: guides, scripts, procedures, course notes, catalogues — too
long to put in a prompt, searched passage by passage when a question needs
them.

WHERE THE DOCUMENTS LIVE
    The folder `base_de_données/` at the project root. Drop a file in it (or
    ask JARVIS to add one) and it is indexed on the next search. Supported:
    .txt .md .csv .json .html .pdf .docx .pptx. A changed file is re-indexed,
    a deleted one is forgotten.

HOW A SEARCH WORKS
    Each document is cut into passages of about 900 characters along its own
    paragraphs, each passage carrying the heading it sits under. A question is
    ranked two ways and the two rankings are fused (reciprocal rank fusion):
      • by meaning — Gemini embeddings (core.gemini.embed), cosine similarity;
      • by words   — BM25 over the passages, accent- and case-insensitive.
    Words alone still work with no network or no quota; meaning alone misses
    exact codes and names ("ODPC 9463"); together they find both.

STORAGE
    memory/knowledge.db (SQLite, already in .gitignore as memory/*.db). The
    vectors are float32 blobs; the whole index is loaded into numpy for a
    search, which is instant for thousands of passages.
"""
from __future__ import annotations

import hashlib
import json
import math
import re
import sqlite3
import threading
import time
import unicodedata
from collections import Counter
from pathlib import Path

import numpy as np

_BASE = Path(__file__).resolve().parent.parent
KNOWLEDGE_DIR = _BASE / "base_de_données"
DB_PATH = Path(__file__).resolve().parent / "knowledge.db"

EXTS = {".txt", ".md", ".csv", ".json", ".html", ".htm", ".pdf", ".docx", ".pptx"}
CHUNK = 900
OVERLAP = 150
_lock = threading.RLock()


# ── reading files ────────────────────────────────────────────────────────────

def read_text(path: Path) -> str:
    ext = path.suffix.lower()
    if ext == ".pdf":
        try:
            import pdfplumber
            with pdfplumber.open(path) as pdf:
                return "\n\n".join((pg.extract_text() or "") for pg in pdf.pages)
        except Exception:
            import PyPDF2
            with open(path, "rb") as f:
                return "\n\n".join((pg.extract_text() or "") for pg in PyPDF2.PdfReader(f).pages)
    if ext == ".docx":
        from docx import Document
        doc = Document(path)
        parts = [p.text for p in doc.paragraphs]
        for table in doc.tables:
            for row in table.rows:
                parts.append(" | ".join(c.text.strip() for c in row.cells))
        return "\n".join(parts)
    if ext == ".pptx":
        from pptx import Presentation
        out = []
        for i, slide in enumerate(Presentation(path).slides, 1):
            texts = [sh.text_frame.text for sh in slide.shapes if getattr(sh, "has_text_frame", False)]
            out.append(f"## Diapositive {i}\n" + "\n".join(t for t in texts if t.strip()))
        return "\n\n".join(out)
    raw = path.read_text(encoding="utf-8", errors="ignore")
    if ext in (".html", ".htm"):
        from bs4 import BeautifulSoup
        return BeautifulSoup(raw, "html.parser").get_text("\n")
    if ext == ".json":
        try:
            return json.dumps(json.loads(raw), ensure_ascii=False, indent=1)
        except ValueError:
            return raw
    return raw


# ── cutting into passages ────────────────────────────────────────────────────

_HEADING = re.compile(r"^\s*(#{1,6}\s+.+|\[.{3,120}\]|MODULE\b.+|[A-ZÀ-Ý0-9][A-ZÀ-Ý0-9 &'’:,.\-—/()]{6,120})\s*$")


def _is_heading(line: str) -> bool:
    s = line.strip()
    if not s or set(s) <= set("=-_*#~ "):
        return False
    return bool(_HEADING.match(s)) and len(s) <= 120


def chunk_text(text: str) -> list[tuple[str, str]]:
    """[(heading, passage)] — paragraph-aligned, with a short overlap."""
    lines = text.replace("\r\n", "\n").split("\n")
    blocks: list[tuple[str, str]] = []      # (heading, paragraph)
    heading, para = "", []
    for line in lines:
        if _is_heading(line):
            if para:
                blocks.append((heading, "\n".join(para)))
                para = []
            heading = line.strip().strip("#[] ").strip()
            continue
        if not line.strip() or set(line.strip()) <= set("=-_*~"):
            if para:
                blocks.append((heading, "\n".join(para)))
                para = []
            continue
        para.append(line.rstrip())
    if para:
        blocks.append((heading, "\n".join(para)))

    out: list[tuple[str, str]] = []
    cur_head, cur = "", ""
    for head, p in blocks:
        # a single long paragraph is cut on sentence ends
        pieces = [p] if len(p) <= CHUNK * 1.4 else _split_sentences(p)
        for piece in pieces:
            if cur and (head != cur_head or len(cur) + len(piece) > CHUNK):
                out.append((cur_head, cur.strip()))
                tail = cur[-OVERLAP:] if head == cur_head else ""
                cur = (tail.split(" ", 1)[-1] + "\n" if tail else "")
            cur_head = head
            cur += piece + "\n"
    if cur.strip():
        out.append((cur_head, cur.strip()))
    return [(h, c) for h, c in out if len(c) > 20]


def _split_sentences(p: str) -> list[str]:
    parts, cur = [], ""
    for s in re.split(r"(?<=[.!?;])\s+", p):
        if cur and len(cur) + len(s) > CHUNK:
            parts.append(cur.strip())
            cur = ""
        cur += s + " "
    if cur.strip():
        parts.append(cur.strip())
    return parts


# ── words, for BM25 ──────────────────────────────────────────────────────────

_STOP = set("""le la les un une des de du d l et ou a à au aux en dans pour par sur
avec sans ce cet cette ces se sa son ses leur leurs il elle ils elles on nous vous
je tu me te ne pas plus que qui quoi dont est sont été être avoir ai as a ont
the a an of to in on for and or is are be with as at by it this that""".split())


def _words(text: str) -> list[str]:
    t = unicodedata.normalize("NFKD", text.lower())
    t = "".join(c for c in t if not unicodedata.combining(c))
    return [w for w in re.findall(r"[a-z0-9]+", t) if w not in _STOP and len(w) > 1]


# ── the store ────────────────────────────────────────────────────────────────

def _db() -> sqlite3.Connection:
    con = sqlite3.connect(DB_PATH)
    con.execute("""CREATE TABLE IF NOT EXISTS docs (
        path TEXT PRIMARY KEY, mtime REAL, size INTEGER, sha TEXT, indexed_at REAL)""")
    con.execute("""CREATE TABLE IF NOT EXISTS chunks (
        id INTEGER PRIMARY KEY AUTOINCREMENT, path TEXT, idx INTEGER,
        heading TEXT, text TEXT, vec BLOB)""")
    con.execute("CREATE INDEX IF NOT EXISTS chunks_path ON chunks(path)")
    return con


def _files() -> list[Path]:
    if not KNOWLEDGE_DIR.is_dir():
        return []
    return sorted(p for p in KNOWLEDGE_DIR.rglob("*")
                  if p.is_file() and p.suffix.lower() in EXTS
                  and not any(part.startswith(".") for part in p.relative_to(KNOWLEDGE_DIR).parts))


def _rel(p: Path) -> str:
    return str(p.relative_to(KNOWLEDGE_DIR))


def _embed(texts: list[str], task: str):
    try:
        from core import gemini
        return gemini.embed(texts, task=task)
    except Exception as e:                                   # noqa: BLE001
        print(f"[Knowledge] embeddings unavailable: {e}")
        return None


def sync(log=print) -> dict:
    """Bring the index in line with the folder. Returns what changed."""
    with _lock:
        KNOWLEDGE_DIR.mkdir(exist_ok=True)
        con = _db()
        try:
            known = {r[0]: r for r in con.execute("SELECT path, mtime, size, sha FROM docs")}
            files = {_rel(p): p for p in _files()}
            added, updated, removed, failed = [], [], [], []

            for rel in set(known) - set(files):
                con.execute("DELETE FROM chunks WHERE path=?", (rel,))
                con.execute("DELETE FROM docs WHERE path=?", (rel,))
                removed.append(rel)

            for rel, p in files.items():
                st = p.stat()
                row = known.get(rel)
                if row and abs(row[1] - st.st_mtime) < 1e-6 and row[2] == st.st_size:
                    continue
                data = p.read_bytes()
                sha = hashlib.sha1(data).hexdigest()
                if row and row[3] == sha:
                    con.execute("UPDATE docs SET mtime=?, size=? WHERE path=?",
                                (st.st_mtime, st.st_size, rel))
                    continue
                try:
                    chunks = chunk_text(read_text(p))
                except Exception as e:                       # noqa: BLE001
                    failed.append(f"{rel} ({e})")
                    continue
                con.execute("DELETE FROM chunks WHERE path=?", (rel,))
                con.executemany(
                    "INSERT INTO chunks(path, idx, heading, text, vec) VALUES (?,?,?,?,NULL)",
                    [(rel, i, h, c) for i, (h, c) in enumerate(chunks)])
                con.execute("INSERT OR REPLACE INTO docs VALUES (?,?,?,?,?)",
                            (rel, st.st_mtime, st.st_size, sha, time.time()))
                (updated if row else added).append(rel)
            con.commit()

            # vectors for every passage that has none yet (new, or embedded
            # while offline last time)
            todo = con.execute("SELECT id, heading, text FROM chunks WHERE vec IS NULL").fetchall()
            embedded = 0
            if todo:
                vecs = _embed([f"{h}\n{t}" if h else t for _, h, t in todo], "RETRIEVAL_DOCUMENT")
                if vecs:
                    con.executemany("UPDATE chunks SET vec=? WHERE id=?",
                                    [(np.asarray(v, dtype=np.float32).tobytes(), cid)
                                     for (cid, _, _), v in zip(todo, vecs)])
                    con.commit()
                    embedded = len(vecs)
            result = {"added": added, "updated": updated, "removed": removed,
                      "failed": failed, "embedded": embedded,
                      "unembedded": len(todo) - embedded}
            if added or updated or removed or failed:
                log(f"[Knowledge] index: +{len(added)} ~{len(updated)} -{len(removed)} "
                    f"({embedded} passages embedded){' — failed: ' + ', '.join(failed) if failed else ''}")
            return result
        finally:
            con.close()


def search(query: str, k: int = 5, source: str = "") -> list[dict]:
    """The best passages for `query`: [{path, heading, text, score}]."""
    with _lock:
        con = _db()
        try:
            sql = "SELECT id, path, heading, text, vec FROM chunks"
            args: tuple = ()
            if source:
                sql += " WHERE path LIKE ?"
                args = (f"%{source}%",)
            rows = con.execute(sql, args).fetchall()
        finally:
            con.close()
    if not rows or not str(query or "").strip():
        return []

    # ── words: BM25 ──
    docs = [_words(f"{r[2]} {r[3]}") for r in rows]
    q = _words(query)
    N = len(docs)
    avg = sum(len(d) for d in docs) / max(1, N)
    df = Counter(w for d in docs for w in set(d))
    bm = np.zeros(N)
    for i, d in enumerate(docs):
        tf = Counter(d)
        for w in set(q):
            if w in tf:
                idf = math.log(1 + (N - df[w] + 0.5) / (df[w] + 0.5))
                f = tf[w]
                bm[i] += idf * f * 2.2 / (f + 1.2 * (0.25 + 0.75 * len(d) / max(1.0, avg)))

    # ── meaning: cosine ──
    cos = None
    have = [i for i, r in enumerate(rows) if r[4]]
    if have:
        qv = _embed([query], "RETRIEVAL_QUERY")
        if qv:
            qv = np.asarray(qv[0], dtype=np.float32)
            mat = np.stack([np.frombuffer(rows[i][4], dtype=np.float32) for i in have])
            sims = mat @ qv / (np.linalg.norm(mat, axis=1) * np.linalg.norm(qv) + 1e-9)
            cos = np.full(N, -1.0)
            cos[have] = sims

    # ── fuse the two rankings ──
    fused = np.zeros(N)
    rank_bm = np.argsort(-bm)
    for r, i in enumerate(rank_bm[:50]):
        if bm[i] > 0:
            fused[i] += 1.0 / (60 + r)
    if cos is not None:
        for r, i in enumerate(np.argsort(-cos)[:50]):
            fused[i] += 1.0 / (60 + r)
    order = [i for i in np.argsort(-fused) if fused[i] > 0][:max(1, int(k))]
    return [{"path": rows[i][1], "heading": rows[i][2], "text": rows[i][3],
             "score": round(float(fused[i]) * 100, 2)} for i in order]


def stats() -> list[dict]:
    with _lock:
        con = _db()
        try:
            rows = con.execute("""SELECT d.path, d.indexed_at, COUNT(c.id), SUM(c.vec IS NOT NULL)
                                  FROM docs d LEFT JOIN chunks c ON c.path=d.path
                                  GROUP BY d.path ORDER BY d.path""").fetchall()
        finally:
            con.close()
    return [{"path": p, "indexed_at": t, "passages": n or 0, "embedded": int(e or 0)}
            for p, t, n, e in rows]


def format_results(results: list[dict], limit_chars: int = 5000) -> str:
    """Passages as the model should read them: source, section, text."""
    out, used = [], 0
    for n, r in enumerate(results, 1):
        head = f"[{n}] {r['path']}" + (f" — {r['heading']}" if r["heading"] else "")
        block = f"{head}\n{r['text']}"
        if used + len(block) > limit_chars and out:
            break
        out.append(block)
        used += len(block)
    return "\n\n".join(out)
