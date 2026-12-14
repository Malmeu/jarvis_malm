"""plugins/_jrv_disc.py — Système de Disques / Cartouches `.jrv` pour JARVIS.

Un fichier `.jrv` est une archive ZIP portable contenant :
- `manifest.json` (métadonnées : nom, description, version, auteur, faits mémoire)
- `docs/...`      (documents .pdf, .md, .txt, .docx, .pptx, .csv, .json, .html)

Permet de créer, insérer (monter + indexer dans le RAG + mémoire longue),
lister et éjecter des disques `.jrv`.
"""
from __future__ import annotations

import json
import re
import shutil
import zipfile
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

_BASE = Path(__file__).resolve().parent.parent
DISCS_DIR = _BASE / "base_de_données" / "disques"


def _safe_slug(name: str) -> str:
    s = re.sub(r"[^a-zA-Z0-9_-]+", "_", (name or "").strip()).strip("_")
    return s or "disque"


def create_disc(
    source: str | Path,
    disc_name: str = "",
    output_path: Optional[str | Path] = None,
    description: str = "",
    memory_facts: Optional[dict[str, str]] = None,
) -> Path:
    """Empaquette un dossier (ou fichier) dans une cartouche `.jrv`."""
    src = Path(source).expanduser().resolve()
    if not src.exists():
        raise FileNotFoundError(f"Source introuvable : {src}")

    name = (disc_name or src.stem).strip()
    slug = _safe_slug(name)

    if output_path:
        out = Path(output_path).expanduser().resolve()
        if out.suffix.lower() != ".jrv":
            out = out.with_suffix(".jrv")
    else:
        desktop = Path.home() / "Desktop"
        desktop.mkdir(parents=True, exist_ok=True)
        out = desktop / f"{slug}.jrv"

    out.parent.mkdir(parents=True, exist_ok=True)

    from memory.knowledge import EXTS
    files_to_pack: list[tuple[Path, str]] = []
    if src.is_file():
        files_to_pack.append((src, f"docs/{src.name}"))
    else:
        for p in sorted(src.rglob("*")):
            if p.is_file() and p.suffix.lower() in EXTS and not p.name.startswith("."):
                rel = p.relative_to(src)
                files_to_pack.append((p, f"docs/{rel.as_posix()}"))

    if not files_to_pack:
        raise ValueError("Aucun document supporté trouvé (.pdf, .md, .txt, .docx, .pptx, .csv, .json, .html).")

    manifest = {
        "format": "jarvis-disc-v1",
        "name": name,
        "slug": slug,
        "description": description or f"Disque de connaissances {name} ({len(files_to_pack)} document(s))",
        "created": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "files_count": len(files_to_pack),
        "memory_facts": memory_facts or {},
    }

    with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2))
        for fp, arcname in files_to_pack:
            zf.write(fp, arcname)

    return out


def insert_disc(jrv_path: str | Path) -> dict[str, Any]:
    """Insère un disque `.jrv` : extrait dans `base_de_données/disques/`, indexe RAG et met en mémoire."""
    p = Path(jrv_path).expanduser().resolve()
    if not p.exists() or not p.is_file():
        return {"ok": False, "error": f"Fichier introuvable : {p}"}
    if p.suffix.lower() != ".jrv":
        return {"ok": False, "error": "Le fichier doit avoir l'extension .jrv"}

    from memory.knowledge import EXTS, sync as kb_sync
    from memory.memory_manager import update_memory

    DISCS_DIR.mkdir(parents=True, exist_ok=True)

    manifest: dict[str, Any] = {}
    extracted_files: list[str] = []

    if zipfile.is_zipfile(p):
        with zipfile.ZipFile(p, "r") as zf:
            if "manifest.json" in zf.namelist():
                try:
                    manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
                except Exception:
                    manifest = {}

            disc_name = str(manifest.get("name") or p.stem).strip()
            slug = _safe_slug(str(manifest.get("slug") or disc_name))
            mount_dir = DISCS_DIR / slug
            if mount_dir.exists():
                shutil.rmtree(mount_dir)
            mount_dir.mkdir(parents=True, exist_ok=True)

            if not manifest:
                manifest = {
                    "format": "jarvis-disc-v1",
                    "name": disc_name,
                    "slug": slug,
                    "description": f"Disque importé depuis {p.name}",
                    "created": datetime.now().strftime("%Y-%m-%d %H:%M"),
                }
            manifest["mounted_at"] = datetime.now().strftime("%Y-%m-%d %H:%M")
            (mount_dir / "_manifest.json").write_text(
                json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
            )

            for member in zf.infolist():
                if member.is_dir():
                    continue
                rel = Path(member.filename)
                if rel.is_absolute() or ".." in rel.parts or member.filename == "manifest.json":
                    continue
                parts = rel.parts[1:] if (len(rel.parts) > 1 and rel.parts[0] == "docs") else rel.parts
                if not parts:
                    continue
                target = (mount_dir / Path(*parts)).resolve()
                if not str(target).startswith(str(mount_dir.resolve())):
                    continue
                if target.suffix.lower() not in EXTS:
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                with zf.open(member) as src_f, target.open("wb") as dst_f:
                    shutil.copyfileobj(src_f, dst_f)
                extracted_files.append(target.name)
    else:
        # Support direct des fichiers texte / Markdown / JSON renommés en .jrv
        raw_text = p.read_text(encoding="utf-8", errors="ignore").strip()
        if not raw_text:
            return {"ok": False, "error": f"Le fichier '{p.name}' est vide."}
        disc_name = p.stem
        slug = _safe_slug(disc_name)
        mount_dir = DISCS_DIR / slug
        if mount_dir.exists():
            shutil.rmtree(mount_dir)
        mount_dir.mkdir(parents=True, exist_ok=True)

        ext = ".txt"
        try:
            parsed = json.loads(raw_text)
            if isinstance(parsed, dict) and parsed.get("name"):
                disc_name = str(parsed["name"])
            ext = ".json"
        except Exception:
            if raw_text.lstrip().startswith("#"):
                ext = ".md"

        manifest = {
            "format": "jarvis-disc-text-v1",
            "name": disc_name,
            "slug": slug,
            "description": f"Disque texte importé depuis {p.name}",
            "created": datetime.now().strftime("%Y-%m-%d %H:%M"),
            "mounted_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
        }
        (mount_dir / "_manifest.json").write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        out_doc = mount_dir / f"{slug}{ext}"
        out_doc.write_text(raw_text, encoding="utf-8")
        extracted_files.append(out_doc.name)

    if not extracted_files:
        return {"ok": False, "error": "Le disque .jrv ne contient aucun document indexable."}

    # Synchroniser l'index RAG (embeddings + BM25)
    sync_res = kb_sync()

    # Injecter dans la mémoire longue
    mem_update: dict[str, Any] = {
        "projects": {
            f"disque_jrv_{slug}": (
                f"Disque .jrv '{disc_name}' monté ({len(extracted_files)} document(s)) : "
                f"{manifest.get('description', '')}"
            ),
        }
    }
    extra_facts = manifest.get("memory_facts")
    if isinstance(extra_facts, dict) and extra_facts:
        mem_update["notes"] = {f"{slug}_{k}": str(v) for k, v in extra_facts.items()}
    update_memory(mem_update)

    return {
        "ok": True,
        "name": disc_name,
        "slug": slug,
        "description": manifest.get("description", ""),
        "files_count": len(extracted_files),
        "files": extracted_files,
        "embedded": sync_res.get("embedded", 0),
        "mount_dir": str(mount_dir),
    }


def list_discs() -> list[dict[str, Any]]:
    """Liste tous les disques `.jrv` actuellement montés dans JARVIS."""
    if not DISCS_DIR.is_dir():
        return []
    out = []
    for d in sorted(DISCS_DIR.iterdir()):
        if not d.is_dir() or d.name.startswith("."):
            continue
        mf = d / "_manifest.json"
        meta = {}
        if mf.exists():
            try:
                meta = json.loads(mf.read_text(encoding="utf-8"))
            except Exception:
                meta = {}
        files = [f.name for f in d.rglob("*") if f.is_file() and not f.name.startswith("_")]
        out.append({
            "name": meta.get("name") or d.name,
            "slug": d.name,
            "description": meta.get("description") or "",
            "mounted_at": meta.get("mounted_at") or "",
            "files_count": len(files),
            "files": files,
        })
    return out


def eject_disc(disc_name: str) -> dict[str, Any]:
    """Éjecte (retire) un disque `.jrv` de la base de données et de la mémoire."""
    slug = _safe_slug(disc_name)
    if not DISCS_DIR.is_dir():
        return {"ok": False, "error": "Aucun disque monté."}

    target = DISCS_DIR / slug
    if not target.exists():
        # Chercher par correspondance partielle insensible à la casse
        low = disc_name.strip().lower()
        match = next((d for d in DISCS_DIR.iterdir() if d.is_dir() and low in d.name.lower()), None)
        if match is None:
            return {"ok": False, "error": f"Disque '{disc_name}' introuvable."}
        target = match
        slug = match.name

    shutil.rmtree(target)

    from memory.knowledge import sync as kb_sync
    sync_res = kb_sync()

    try:
        from memory.memory_manager import load_memory, save_memory
        mem = load_memory()
        mem.get("projects", {}).pop(f"disque_jrv_{slug}", None)
        notes = mem.get("notes", {})
        for k in list(notes.keys()):
            if k.startswith(f"{slug}_"):
                del notes[k]
        save_memory(mem)
    except Exception:
        pass

    return {"ok": True, "slug": slug, "removed": sync_res.get("removed", [])}
