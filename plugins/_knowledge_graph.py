"""plugins/_knowledge_graph.py — Constructeur du graphe de connaissances 3D façon Obsidian.

Agrège toutes les connaissances actuelles de JARVIS en un graphe 3D dense :
1. Base documentaire RAG (`memory/knowledge.db` : tous les documents + tous leurs passages)
2. Mémoire longue (`memory/long_term.json` : identité, préférences, projets, notes, sessions, monitors)
3. Agents autonomes (`agents/*.md`)
4. Plugins vocaux (`plugins/*.py`) et Actions natives (`actions/*.py`)
5. Sessions de formation (`formations/`)

Calcule des coordonnées 3D `(x, y, z)` en constellation sphérique avec grappes
en « pissenlit » autour des hubs principaux et liens transversaux (backlinks).
"""
from __future__ import annotations

import math
import sqlite3
from pathlib import Path
from typing import Any

_BASE = Path(__file__).resolve().parent.parent


def _add_node(nodes: dict[str, dict], nid: str, label: str, cat: str,
              content: str, size: float = 8.0, meta: str = "") -> None:
    if nid in nodes:
        return
    nodes[nid] = {
        "id": nid,
        "label": label,
        "cat": cat,       # hub | rag | memory | agent | plugin | action | formation
        "content": content,
        "size": size,
        "meta": meta,
        "x": 0.0,
        "y": 0.0,
        "z": 0.0,
    }


def _add_edge(edges: list[tuple[str, str]], a: str, b: str, seen: set[tuple[str, str]]) -> None:
    if a == b:
        return
    pair = (a, b) if a < b else (b, a)
    if pair not in seen:
        seen.add(pair)
        edges.append((a, b))


def build_knowledge_graph() -> dict[str, Any]:
    """Construit le graphe 3D complet de toutes les données et connaissances de JARVIS."""
    nodes: dict[str, dict] = {}
    edges: list[tuple[str, str]] = []
    seen_edges: set[tuple[str, str]] = set()

    _add_node(
        nodes, "core:jarvis", "JARVIS", "hub",
        "Noyau central de connaissances de JARVIS.\n\n"
        "Relie en 3D votre base documentaire RAG, votre mémoire longue, "
        "vos agents autonomes, vos modules vocaux, vos actions système et vos formations.",
        size=16.0, meta="Noyau Central",
    )

    # ── 1. Base RAG (memory/knowledge.db) ───────────────────────────────────
    _add_node(
        nodes, "cat:rag", "Base RAG", "hub",
        "Base documentaire vectorisée (SQLite + Embeddings + BM25) issue de `base_de_données/`.",
        size=14.0, meta="Hub Documentaire",
    )
    _add_edge(edges, "core:jarvis", "cat:rag", seen_edges)

    db_path = _BASE / "memory" / "knowledge.db"
    if db_path.exists():
        try:
            con = sqlite3.connect(db_path)
            docs = con.execute("SELECT path, size FROM docs ORDER BY path").fetchall()
            for doc_path, _doc_size in docs:
                doc_id = f"ragdoc:{doc_path}"
                short = Path(doc_path).stem
                if len(short) > 28:
                    short = short[:25] + "..."
                rows = con.execute(
                    "SELECT idx, heading, text FROM chunks WHERE path=? ORDER BY idx", (doc_path,)
                ).fetchall()

                preview = "\n\n".join(
                    (f"### {h}\n{t}" if h else t) for _, h, t in rows[:6]
                )
                _add_node(
                    nodes, doc_id, short, "hub",
                    f"📄 **Document** : `{doc_path}`\n📦 **Passages indexés** : {len(rows)}\n\n{preview}",
                    size=12.5, meta=f"Document RAG ({len(rows)} passages)",
                )
                _add_edge(edges, "cat:rag", doc_id, seen_edges)

                # Créer un nœud par passage (chunk) pour obtenir les grappes denses façon Obsidian
                for idx, heading, text in rows:
                    cid = f"ragchunk:{doc_path}:{idx}"
                    h_clean = (heading or f"Passage {idx + 1}").strip()
                    lbl = h_clean if len(h_clean) <= 22 else h_clean[:19] + "..."
                    _add_node(
                        nodes, cid, lbl, "rag",
                        f"📌 **Section** : {h_clean}\n📄 **Source** : `{doc_path}` (#{idx + 1})\n\n{text}",
                        size=5.5, meta="Passage RAG",
                    )
                    _add_edge(edges, doc_id, cid, seen_edges)
            con.close()
        except Exception as e:
            print(f"[KnowledgeGraph] Erreur lecture DB RAG: {e}")

    # ── 2. Mémoire Longue (memory/long_term.json) ───────────────────────────
    _add_node(
        nodes, "cat:memory", "Mémoire Longue", "hub",
        "Faits persistants, préférences, projets, veilles et historique dans `memory/long_term.json`.",
        size=14.0, meta="Hub Mémoire",
    )
    _add_edge(edges, "core:jarvis", "cat:memory", seen_edges)

    try:
        from memory.memory_manager import load_memory
        mem = load_memory()
        cat_labels = {
            "identity": "Identité",
            "preferences": "Préférences",
            "projects": "Projets actifs",
            "notes": "Notes mémorisées",
        }
        for key, label in cat_labels.items():
            entries = mem.get(key) or {}
            if not isinstance(entries, dict) or not entries:
                continue
            cid = f"memcat:{key}"
            _add_node(nodes, cid, label, "hub", f"Catégorie mémoire : **{label}** ({len(entries)} entrées).", size=11.0, meta="Mémoire")
            _add_edge(edges, "cat:memory", cid, seen_edges)
            for k, v in entries.items():
                val = v.get("value", "") if isinstance(v, dict) else str(v)
                upd = v.get("updated", "") if isinstance(v, dict) else ""
                nid = f"mem:{key}:{k}"
                nlabel = k.replace("_", " ")[:22]
                _add_node(
                    nodes, nid, nlabel, "memory",
                    f"🧠 **{k}** ({label})\n" + (f"📅 {upd}\n\n" if upd else "\n") + str(val),
                    size=6.5, meta="Fait mémoire",
                )
                _add_edge(edges, cid, nid, seen_edges)

        monitors = mem.get("monitors") or {}
        if isinstance(monitors, dict) and monitors:
            mid = "memcat:monitors"
            _add_node(nodes, mid, "Veilles & Suivis", "hub", f"{len(monitors)} sujets surveillés.", size=10.5, meta="Mémoire")
            _add_edge(edges, "cat:memory", mid, seen_edges)
            for mk, mv in monitors.items():
                topic = mv.get("topic", mk) if isinstance(mv, dict) else mk
                mnid = f"mon:{mk}"
                _add_node(nodes, mnid, str(topic)[:22], "memory", f"👁️ **Veille** : {topic}\n\n{mv}", size=6.0, meta="Veille")
                _add_edge(edges, mid, mnid, seen_edges)

        sessions = mem.get("sessions") or []
        if sessions:
            sid = "memcat:sessions"
            _add_node(nodes, sid, "Sessions", "hub", f"{len(sessions)} résumés de conversations.", size=10.5, meta="Mémoire")
            _add_edge(edges, "cat:memory", sid, seen_edges)
            for idx, s in enumerate(sessions[-10:]):
                if isinstance(s, dict):
                    s_nid = f"memsess:{idx}"
                    dt = s.get("date", "?")
                    _add_node(
                        nodes, s_nid, f"Session {dt}", "memory",
                        f"🗓️ **Date** : {dt}\n\n{s.get('summary', '')}",
                        size=6.0, meta="Session",
                    )
                    _add_edge(edges, sid, s_nid, seen_edges)
    except Exception as e:
        print(f"[KnowledgeGraph] Erreur lecture mémoire: {e}")

    # ── 3. Agents autonomes (agents/*.md) ───────────────────────────────────
    _add_node(nodes, "cat:agents", "Agents IA", "hub", "Agents spécialisés dans `agents/*.md`.", size=13.0, meta="Hub Agents")
    _add_edge(edges, "core:jarvis", "cat:agents", seen_edges)

    agents_dir = _BASE / "agents"
    if agents_dir.is_dir():
        for md in sorted(agents_dir.glob("*.md")):
            txt = md.read_text(encoding="utf-8", errors="ignore")
            aid = f"agent:{md.stem}"
            _add_node(nodes, aid, f"Agent {md.stem}", "agent", f"🤖 **Fichier** : `agents/{md.name}`\n\n{txt[:3000]}", size=9.5, meta="Agent IA")
            _add_edge(edges, "cat:agents", aid, seen_edges)

    # ── 4. Plugins & Modules vocaux (plugins/*.py) ──────────────────────────
    _add_node(nodes, "cat:plugins", "Modules & Plugins", "hub", "Compétences vocales et connecteurs dans `plugins/`.", size=13.5, meta="Hub Plugins")
    _add_edge(edges, "core:jarvis", "cat:plugins", seen_edges)

    try:
        from core.plugin_loader import discover_plugins
        reg = discover_plugins(_BASE / "plugins", set(), lambda _m: None)
        for pname, rec in reg._plugins.items():
            pid = f"plugin:{pname}"
            _add_node(
                nodes, pid, pname.replace("_", " "), "plugin",
                f"🧩 **Plugin** : `{pname}` (`{rec.file}`)\n\n{rec.description}",
                size=9.0, meta="Plugin actif",
            )
            _add_edge(edges, "cat:plugins", pid, seen_edges)
    except Exception as e:
        print(f"[KnowledgeGraph] Erreur lecture plugins: {e}")

    # ── 5. Actions natives (actions/*.py) ───────────────────────────────────
    _add_node(nodes, "cat:actions", "Actions Système", "hub", "Outils natifs du cœur de JARVIS (`actions/*.py`).", size=13.0, meta="Hub Actions")
    _add_edge(edges, "core:jarvis", "cat:actions", seen_edges)

    actions_dir = _BASE / "actions"
    if actions_dir.is_dir():
        for py in sorted(actions_dir.glob("*.py")):
            if py.name.startswith("_"):
                continue
            aid = f"action:{py.stem}"
            _add_node(
                nodes, aid, py.stem.replace("_", " "), "action",
                f"⚡ **Action native** : `actions/{py.name}`",
                size=6.5, meta="Action native",
            )
            _add_edge(edges, "cat:actions", aid, seen_edges)

    # ── 6. Formations (formations/) ─────────────────────────────────────────
    form_dir = _BASE / "formations"
    if form_dir.is_dir():
        sessions_dirs = [d for d in sorted(form_dir.iterdir()) if d.is_dir() and not d.name.startswith("_")]
        if sessions_dirs:
            _add_node(nodes, "cat:formations", "Formations", "hub", "Sessions de formation enregistrées.", size=12.0, meta="Hub Formations")
            _add_edge(edges, "core:jarvis", "cat:formations", seen_edges)
            for fd in sessions_dirs[-10:]:
                fid = f"form:{fd.name}"
                bilan = fd / "bilan.md"
                txt = bilan.read_text(encoding="utf-8", errors="ignore")[:2500] if bilan.exists() else f"Dossier : {fd.name}"
                _add_node(nodes, fid, fd.name[:22], "formation", txt, size=7.0, meta="Session formation")
                _add_edge(edges, "cat:formations", fid, seen_edges)

    # ── 7. Liens transversaux (Backlinks façon Obsidian) ────────────────────
    domain_keywords = [
        ("graad", ["dpc", "graad", "agencedpc", "odpc", "9463"]),
        ("secure_academy", ["secure_academy", "secure academy", "collabl", "tcf", "advf", "ssiap 1"]),
        ("illico", ["illico", "courneuve", "acrr", "7 agents"]),
        ("ringover", ["ringover", "mcp", "audit_appel", "souffleur"]),
        ("vision", ["webcam", "emotion", "vision_tracker"]),
        ("formation", ["formation", "candidat", "quiz"]),
    ]
    for _dom, kws in domain_keywords:
        matched = [
            nid for nid, nd in nodes.items()
            if not nid.startswith("cat:") and nid != "core:jarvis"
            and any(k in (nd["label"] + " " + nd["id"] + " " + nd["content"][:300]).lower() for k in kws)
        ]
        hubs = [nid for nid in matched if nodes[nid]["size"] >= 8.5]
        for i in range(len(hubs)):
            for j in range(i + 1, len(hubs)):
                _add_edge(edges, hubs[i], hubs[j], seen_edges)

    # ── 8. Disposition 3D sphérique en grappes ──────────────────────────────
    _layout_3d(nodes, edges)

    return {
        "nodes": list(nodes.values()),
        "edges": edges,
        "stats": {
            "total_nodes": len(nodes),
            "total_edges": len(edges),
        },
    }


def _fib_sphere_point(i: int, n: int, radius: float) -> tuple[float, float, float]:
    """Point uniformément réparti sur une sphère 3D (spirale de Fibonacci)."""
    if n <= 1:
        return (radius, 0.0, 0.0)
    phi = math.acos(1.0 - 2.0 * (i + 0.5) / n)
    theta = math.pi * (1.0 + math.sqrt(5.0)) * i
    return (
        radius * math.sin(phi) * math.cos(theta),
        radius * math.cos(phi),
        radius * math.sin(phi) * math.sin(theta),
    )


def _layout_3d(nodes: dict[str, dict], edges: list[tuple[str, str]]) -> None:
    """Positionne les hubs et leurs satellites en constellation 3D sphérique."""
    if not nodes:
        return

    adj: dict[str, list[str]] = {nid: [] for nid in nodes}
    for a, b in edges:
        if a in adj and b in adj:
            adj[a].append(b)
            adj[b].append(a)

    nodes["core:jarvis"]["x"] = 0.0
    nodes["core:jarvis"]["y"] = 0.0
    nodes["core:jarvis"]["z"] = 0.0

    # 1. Catégories principales sur une sphère interne (rayon 150)
    cats = [nid for nid in nodes if nid.startswith("cat:")]
    placed = {"core:jarvis"}
    for idx, cid in enumerate(cats):
        x, y, z = _fib_sphere_point(idx, len(cats), 150.0)
        nodes[cid]["x"], nodes[cid]["y"], nodes[cid]["z"] = x, y, z
        placed.add(cid)

    # 2. Sous-hubs / Documents / Agents / Plugins autour de leur catégorie (rayon 250)
    level1 = []
    for cid in cats:
        children = [nb for nb in adj[cid] if nb not in placed]
        cx, cy, cz = nodes[cid]["x"], nodes[cid]["y"], nodes[cid]["z"]
        for c_idx, child_id in enumerate(children):
            dx, dy, dz = _fib_sphere_point(c_idx, max(1, len(children)), 125.0)
            nodes[child_id]["x"] = cx + dx
            nodes[child_id]["y"] = cy + dy
            nodes[child_id]["z"] = cz + dz
            placed.add(child_id)
            level1.append(child_id)

    # 3. Feuilles (passages RAG, faits mémoire, etc.) en couronne « pissenlit » autour de chaque parent
    for pid in level1:
        leaves = [nb for nb in adj[pid] if nb not in placed]
        if not leaves:
            continue
        px, py, pz = nodes[pid]["x"], nodes[pid]["y"], nodes[pid]["z"]
        # Pousser légèrement vers l'extérieur pour former la couronne sphérique externe
        norm = math.sqrt(px * px + py * py + pz * pz) or 1.0
        ox, oy, oz = px + (px / norm) * 55.0, py + (py / norm) * 55.0, pz + (pz / norm) * 55.0
        for l_idx, lid in enumerate(leaves):
            r_leaf = 75.0 + (l_idx % 3) * 18.0
            dx, dy, dz = _fib_sphere_point(l_idx, len(leaves), r_leaf)
            nodes[lid]["x"] = ox + dx
            nodes[lid]["y"] = oy + dy
            nodes[lid]["z"] = oz + dz
            placed.add(lid)
