"""plugins/knowledge_graph_module.py — Module vocal « Base de connaissance ».

Permet d'ouvrir par la voix l'interface holographique interactive façon Obsidian
contenant toute la base de données et la mémoire actuelle de JARVIS.
"""
from __future__ import annotations

PLUGIN = {
    "name": "base_de_connaissance",
    "description": (
        "Ouvre et affiche la base de connaissance complète de JARVIS sous forme de graphe "
        "holographique interactif façon Obsidian (contenant toute la base RAG, la mémoire longue, "
        "les agents IA, les modules vocaux et les formations). À appeler dès que l'utilisateur dit : "
        "'jarvis appelle ta base de connaissance', 'ouvre ta base de connaissance', "
        "'affiche ta base de connaissance', ou 'montre ton graphe de connaissances'."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "recherche": {
                "type": "STRING",
                "description": "Optionnel : mot-clé ou nœud à cibler directement à l'ouverture (ex: 'GRAAD', 'Secure Academy', 'Illico', 'Chafia').",
            },
        },
        "required": [],
    },
}


def run(parameters: dict, player=None, session_memory=None) -> str:
    """Construit/affiche le graphe de connaissances holographique sur le HUD."""
    params = parameters or {}
    focus = str(params.get("recherche") or "").strip()

    try:
        from plugins._knowledge_graph import build_knowledge_graph
        data = build_knowledge_graph()
        stats = data.get("stats") or {}
        n_nodes = stats.get("total_nodes", 0)
        n_edges = stats.get("total_edges", 0)

        if player is not None and hasattr(player, "show_knowledge_graph"):
            player.write_log(f"KNOWLEDGE GRAPH: {n_nodes} nœuds, {n_edges} liens affichés.")
            player.show_knowledge_graph(focus)
        elif player is not None:
            player.write_log(f"KNOWLEDGE GRAPH: {n_nodes} nœuds, {n_edges} liens prêts.")

        if focus:
            return (
                f"J'ai ouvert ma base de connaissance holographique avec {n_nodes} nœuds "
                f"et ciblé la recherche sur {focus}. Vous pouvez cliquer sur les nœuds pour les explorer."
            )
        return (
            f"Voici ma base de connaissance holographique interactive : {n_nodes} nœuds et "
            f"{n_edges} connexions regroupant tous vos documents, ma mémoire, mes agents et mes modules."
        )
    except Exception as err:
        if player:
            try:
                player.write_log(f"SYS: base_de_connaissance erreur: {err}")
            except Exception:
                pass
        return f"Impossible d'ouvrir la base de connaissance holographique : {err}"
