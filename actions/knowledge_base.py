"""knowledge_base — search the user's own documents (RAG).

A thin tool over memory/knowledge.py: it brings the index up to date, ranks
passages by meaning and by words, and hands the model the best ones with their
source, so the answer is grounded in the user's documents instead of the
model's general knowledge.
"""
from __future__ import annotations

import shutil
import threading
from pathlib import Path


def knowledge_base(parameters: dict = None, player=None, **_kw) -> str:
    from memory import knowledge as kb

    p = parameters or {}
    action = str(p.get("action") or "search").strip().lower()

    def log(text: str) -> None:
        print(text)
        if player is not None:
            try:
                player.write_log(f"SYS: {text.replace('[Knowledge] ', 'Knowledge base — ')}")
            except Exception:
                pass

    try:
        if action == "search":
            query = str(p.get("query") or "").strip()
            if not query:
                return "Give the question to search the knowledge base for."
            kb.sync(log=log)
            try:
                k = max(1, min(10, int(p.get("count") or 5)))
            except (TypeError, ValueError):
                k = 5
            results = kb.search(query, k=k, source=str(p.get("source") or ""))
            if not results:
                if not kb.stats():
                    return (f"The knowledge base is empty. Documents go in the folder "
                            f"{kb.KNOWLEDGE_DIR} (or ask me to add a file).")
                return "Nothing in the knowledge base matches that question."
            return ("Passages from the user's knowledge base, best first. Answer from them, "
                    "say which document you used, and say so if they do not answer the "
                    "question:\n\n" + kb.format_results(results))

        if action == "list":
            kb.sync(log=log)
            docs = kb.stats()
            if not docs:
                return f"The knowledge base is empty. Folder: {kb.KNOWLEDGE_DIR}"
            rows = [f"- {d['path']} ({d['passages']} passages"
                    f"{'' if d['embedded'] == d['passages'] else ', keyword search only'})"
                    for d in docs]
            return f"{len(docs)} document(s) in the knowledge base:\n" + "\n".join(rows)

        if action == "add":
            src = Path(str(p.get("path") or "").strip().strip('"')).expanduser()
            if not src.is_file():
                return (f"No file at {src}. Find the exact path first "
                        "(file_controller action='find'); never guess it.")
            if src.suffix.lower() not in kb.EXTS:
                return (f"{src.suffix or 'This file type'} cannot be indexed. Supported: "
                        + ", ".join(sorted(kb.EXTS)))
            kb.KNOWLEDGE_DIR.mkdir(exist_ok=True)
            dest = kb.KNOWLEDGE_DIR / src.name
            if src.resolve() != dest.resolve():
                if dest.exists():
                    return f"A document named {src.name} is already in the knowledge base."
                shutil.copy2(src, dest)
            res = kb.sync(log=log)
            n = next((d["passages"] for d in kb.stats() if d["path"] == dest.name), 0)
            if dest.name in res["failed"] or not n:
                return f"Copied {src.name}, but no text could be read from it."
            note = "" if not res["unembedded"] else " (keyword search only for now: embeddings were unavailable)"
            return f"Added {src.name} to the knowledge base: {n} passages indexed{note}."

        if action == "reindex":
            threading.Thread(target=kb.sync, kwargs={"log": log}, daemon=True,
                             name="knowledge-sync").start()
            return "Re-indexing the knowledge base in the background."

        return f"Unknown action {action}. Use search, list, add or reindex."
    except Exception as e:                                   # noqa: BLE001
        return f"The knowledge base failed: {e}"


TOOL = {
    "name": "knowledge_base",
    "description": (
        "Searches the USER'S OWN DOCUMENTS (their knowledge base: guides, scripts, "
        "procedures, course notes, catalogues, company rules) and returns the most "
        "relevant passages with their source. Call it BEFORE answering any question "
        "about the user's work, company, products, procedures or anything their "
        "documents could cover — for example DPC prospecting, objections, quotas, "
        "compliance rules — and answer from the passages, naming the document. "
        "action='search' with 'query' (the question, in the user's words); "
        "action='list' shows the documents; action='add' with 'path' adds a file "
        "(.pdf .docx .pptx .txt .md .csv .json .html); action='reindex' rebuilds the "
        "index. This is not the memory of facts about the user (that is recall_memory)."
    ),
    "brief": "Search the user's documents (RAG). action: search | list | add | reindex.",
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "enum": ["search", "list", "add", "reindex"],
                       "description": "search (default) | list | add | reindex"},
            "query": {"type": "STRING", "description": "For search: the question."},
            "count": {"type": "INTEGER", "description": "For search: passages to return, 1-10 (default 5)."},
            "source": {"type": "STRING",
                       "description": "For search: only documents whose name contains this."},
            "path": {"type": "STRING", "description": "For add: full path of the file to add."},
        },
        "required": ["action"],
    },
    "handler": knowledge_base,
}
