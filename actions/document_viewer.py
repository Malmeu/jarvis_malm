"""document_viewer — open any document in a floating holographic reader on the HUD.

Everything slow (reading, rendering PDF pages) happens here, on the tool's
worker thread; the display only receives finished HTML or page images through
JarvisUI.show_document, which hands them to the Qt thread.

    .pdf                         pages rendered as images (pypdfium2, which
                                 pdfplumber already installs), text if that fails
    .png .jpg .gif .webp .bmp…   shown as an image
    .docx                        paragraphs, headings and tables as HTML
    .pptx                        one section per slide
    .xlsx .csv .tsv              a table (first 500 rows per sheet)
    .md                          rendered Markdown
    .html .htm                   as a page (no scripts run)
    .txt .log .json .py …        plain or monospaced text
"""
from __future__ import annotations

import csv
import html
import io
import threading
from pathlib import Path

_IMAGE = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".tif", ".tiff"}
_CODE = {".py", ".js", ".ts", ".json", ".yaml", ".yml", ".toml", ".ini", ".cfg", ".xml",
         ".sh", ".sql", ".css", ".java", ".c", ".cpp", ".h", ".go", ".rs", ".rb", ".php", ".log"}
_TEXT = {".txt", ".rtf", ".srt", ".vtt"}
_MAX_PAGES = 60
_MAX_ROWS = 500


def _pdf_pages(path: Path) -> list[bytes]:
    import pypdfium2 as pdfium
    pdf = pdfium.PdfDocument(str(path))
    out = []
    try:
        for i in range(min(len(pdf), _MAX_PAGES)):
            img = pdf[i].render(scale=1.6).to_pil()
            buf = io.BytesIO()
            img.convert("RGB").save(buf, "JPEG", quality=85)
            out.append(buf.getvalue())
    finally:
        pdf.close()
    return out


def _pdf_text(path: Path) -> str:
    import pdfplumber
    with pdfplumber.open(path) as pdf:
        return "\n\n".join(f"— page {i} —\n{p.extract_text() or ''}"
                           for i, p in enumerate(pdf.pages[:_MAX_PAGES], 1))


def _table_html(rows, title: str = "") -> str:
    rows = list(rows)[:_MAX_ROWS + 1]
    if not rows:
        return "<p>(vide)</p>"
    head = "".join(f"<th>{html.escape(str(c if c is not None else ''))}</th>" for c in rows[0])
    body = "".join("<tr>" + "".join(f"<td>{html.escape(str(c if c is not None else ''))}</td>"
                                    for c in r) + "</tr>" for r in rows[1:])
    cap = f"<h3>{html.escape(title)}</h3>" if title else ""
    return f"{cap}<table><tr>{head}</tr>{body}</table>"


def _docx_html(path: Path) -> str:
    from docx import Document
    doc = Document(path)
    parts = []
    for p in doc.paragraphs:
        t = html.escape(p.text)
        if not t.strip():
            continue
        style = (p.style.name or "").lower() if p.style is not None else ""
        if style.startswith("heading") or style.startswith("titre") or style == "title":
            lvl = "".join(ch for ch in style if ch.isdigit()) or "1"
            lvl = min(3, max(1, int(lvl)))
            parts.append(f"<h{lvl}>{t}</h{lvl}>")
        elif "list" in style:
            parts.append(f"<p>•&nbsp;{t}</p>")
        else:
            parts.append(f"<p>{t}</p>")
    for table in doc.tables:
        parts.append(_table_html([[c.text for c in row.cells] for row in table.rows]))
    return "".join(parts) or "<p>(aucun texte)</p>"


def _pptx_html(path: Path) -> str:
    from pptx import Presentation
    parts = []
    for i, slide in enumerate(Presentation(path).slides, 1):
        texts = [html.escape(sh.text_frame.text) for sh in slide.shapes
                 if getattr(sh, "has_text_frame", False) and sh.text_frame.text.strip()]
        body = "".join(f"<p>{t.replace(chr(10), '<br>')}</p>" for t in texts)
        parts.append(f"<h2>Diapositive {i}</h2>{body or '<p>(pas de texte)</p>'}<hr>")
    return "".join(parts)


def _xlsx_html(path: Path) -> str:
    import openpyxl
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    try:
        return "".join(_table_html(ws.iter_rows(values_only=True), ws.title) for ws in wb.worksheets)
    finally:
        wb.close()


def build(path: Path) -> tuple[str, object]:
    """(kind, payload) for JarvisUI.show_document. Raises with a readable reason."""
    ext = path.suffix.lower()
    if ext == ".pdf":
        try:
            pages = _pdf_pages(path)
            if pages:
                return "pages", pages
        except Exception as e:                               # noqa: BLE001
            print(f"[Document] PDF render failed, showing text: {e}")
        return "text", _pdf_text(path)
    if ext in _IMAGE:
        return "pages", [path.read_bytes()]
    if ext == ".docx":
        return "html", _docx_html(path)
    if ext == ".pptx":
        return "html", _pptx_html(path)
    if ext in (".xlsx", ".xlsm"):
        return "html", _xlsx_html(path)
    if ext in (".csv", ".tsv"):
        raw = path.read_text(encoding="utf-8", errors="ignore")
        dialect = "excel-tab" if ext == ".tsv" else csv.Sniffer().sniff(raw[:4000], ",;\t|")
        return "html", _table_html(csv.reader(io.StringIO(raw), dialect))
    if ext == ".md":
        return "markdown", path.read_text(encoding="utf-8", errors="ignore")
    if ext in (".html", ".htm"):
        return "html", path.read_text(encoding="utf-8", errors="ignore")
    if ext in _CODE:
        return "code", path.read_text(encoding="utf-8", errors="ignore")[:400_000]
    if ext in _TEXT or not ext:
        return "text", path.read_text(encoding="utf-8", errors="ignore")[:400_000]
    raise ValueError(f"les fichiers {ext} ne peuvent pas être affichés")


def _open_async(player, path: Path) -> None:
    try:
        kind, payload = build(path)
    except Exception as e:                                   # noqa: BLE001
        msg = f"{path.name} n'a pas pu être ouvert : {e}"
        try:
            player.write_log(f"SYS: {msg}")
            player.request_say(f"Dis à l'utilisateur, en une phrase, que {msg}.")
        except Exception:
            pass
        return
    player.show_document(path.name, kind, payload)


def document_viewer(parameters: dict = None, player=None, **_kw) -> str:
    p = parameters or {}
    action = str(p.get("action") or "open").strip().lower()
    if player is None or not callable(getattr(player, "show_document", None)):
        return "There is no display to show a document on."

    if action == "close":
        player.close_document()
        return "Closed the document."

    if action in ("next", "previous", "page"):
        st = player.document_state()
        if not st.get("open"):
            return "No document is open on the display."
        if action == "page":
            try:
                n = int(p.get("page"))
            except (TypeError, ValueError):
                return "Which page?"
            player.document_page(n, False)
            return f"Went to page {n}."
        player.document_page(1 if action == "next" else -1, True)
        return "Turned the page." if st.get("kind") == "pages" else "Scrolled the document."

    raw = str(p.get("path") or "").strip().strip('"').strip("'")
    if raw.lower().startswith("file://"):
        from urllib.parse import unquote, urlparse
        raw = unquote(urlparse(raw).path)
    path = Path(raw).expanduser()
    if not raw or not path.is_file():
        return (f"No file at '{raw}'. Find its exact path first with file_controller "
                f"(action='find') — never guess it.")
    try:
        build_ok = path.suffix.lower() in (_IMAGE | _CODE | _TEXT | {
            ".pdf", ".docx", ".pptx", ".xlsx", ".xlsm", ".csv", ".tsv", ".md", ".html", ".htm", ""})
    except Exception:
        build_ok = False
    if not build_ok:
        return f"{path.suffix} files cannot be shown on the display."
    # Rendering a long PDF takes a moment: answer now, show when ready.
    threading.Thread(target=_open_async, args=(player, path), daemon=True,
                     name="document-open").start()
    return f"status=opening document={path.name} where=floating window on the display"


TOOL = {
    "name": "document_viewer",
    "description": (
        "Opens a DOCUMENT from this computer in a floating holographic window on the "
        "assistant's display, so the user can read it: PDF (real pages), Word, "
        "PowerPoint, Excel/CSV tables, Markdown, web pages, text, code, pictures. "
        "Use it whenever the user wants to SEE or READ a document on screen. For a "
        "file, pass its full path; if you do not have it, find it with "
        "file_controller action='find' first. action='next' / 'previous' turns the "
        "page, action='page' with page goes to a page, action='close' closes it. "
        "To answer questions about a document's CONTENT, use file_processor or "
        "knowledge_base instead; videos go to video_player."
    ),
    "brief": "Show a document in a floating window: open (path) | next | previous | page | close.",
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "enum": ["open", "next", "previous", "page", "close"],
                       "description": "open (default) | next | previous | page | close"},
            "path": {"type": "STRING", "description": "For open: the file's full path."},
            "page": {"type": "INTEGER", "description": "For page: the page number."},
        },
        "required": ["action"],
    },
    "handler": document_viewer,
}
