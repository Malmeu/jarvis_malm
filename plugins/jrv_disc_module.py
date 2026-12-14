"""plugins/jrv_disc_module.py — Gestion vocale des disques `.jrv` pour JARVIS.

Permet d'insérer, créer, lister ou éjecter des cartouches de connaissances `.jrv`
par la voix ou via l'interface.
"""
from __future__ import annotations

from pathlib import Path

PLUGIN = {
    "name": "disque_jrv",
    "description": (
        "Gère les disques / cartouches de connaissances au format `.jrv` : "
        "insérer un fichier `.jrv` dans la base de données et la mémoire de JARVIS ('inserer'), "
        "créer un nouveau disque `.jrv` depuis un dossier ('creer'), "
        "lister les disques montés ('lister') ou éjecter un disque ('ejecter'). "
        "À appeler dès que l'utilisateur parle de disque .jrv, cartouche .jrv, insérer un disque ou éjecter un disque."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {
                "type": "STRING",
                "description": "'inserer' | 'creer' | 'lister' | 'ejecter'",
                "enum": ["inserer", "creer", "lister", "ejecter"],
            },
            "chemin": {
                "type": "STRING",
                "description": "Chemin du fichier `.jrv` (pour 'inserer') ou du dossier source (pour 'creer').",
            },
            "nom": {
                "type": "STRING",
                "description": "Nom du disque (pour 'creer' ou 'ejecter').",
            },
            "description": {
                "type": "STRING",
                "description": "Optionnel (pour 'creer') : courte description du contenu du disque.",
            },
        },
        "required": ["action"],
    },
}


def run(parameters: dict, player=None, session_memory=None) -> str:
    """Point d'entrée du plugin disque_jrv."""
    params = parameters or {}
    action = str(params.get("action") or "lister").strip().lower()
    chemin = str(params.get("chemin") or "").strip()
    nom = str(params.get("nom") or "").strip()
    desc = str(params.get("description") or "").strip()

    try:
        from plugins._jrv_disc import create_disc, eject_disc, insert_disc, list_discs

        if action == "lister":
            discs = list_discs()
            if not discs:
                return "Aucun disque .jrv n'est actuellement inséré dans ma base de données."
            lines = [f"💿 DISQUES .JRV MONTÉS ({len(discs)})", "=" * 40, ""]
            for d in discs:
                lines.append(f"• {d['name']} ({d['files_count']} doc(s)) — {d['description']}")
            if player:
                player.write_log(f"DISQUE .JRV: {len(discs)} disque(s) monté(s)")
                player.show_content("Disques .jrv montés", "\n".join(lines))
            noms = ", ".join(d["name"] for d in discs)
            return f"J'ai actuellement {len(discs)} disque(s) inséré(s) : {noms}."

        if action == "inserer":
            if not chemin:
                # Chercher sur le Bureau si seul le nom est donné
                if nom:
                    cand = Path.home() / "Desktop" / (nom if nom.endswith(".jrv") else f"{nom}.jrv")
                    if cand.exists():
                        chemin = str(cand)
            if not chemin:
                return "Précisez le chemin du fichier .jrv, ou glissez-le directement sur mon interface."
            res = insert_disc(chemin)
            if not res.get("ok"):
                return f"Impossible d'insérer le disque : {res.get('error')}"
            hud = (
                f"💿 DISQUE .JRV INSÉRÉ AVEC SUCCÈS\n"
                f"=====================================\n\n"
                f"📛 Nom : {res['name']}\n"
                f"📄 Documents indexés : {res['files_count']}\n"
                f"🧠 Passages ajoutés au RAG : {res['embedded']}\n"
                f"📝 Description : {res['description']}"
            )
            if player:
                player.write_log(f"DISQUE .JRV: '{res['name']}' monté ({res['files_count']} docs)")
                player.show_content(f"Disque .jrv : {res['name']}", hud)
            return (
                f"Le disque {res['name']} a été inséré avec succès : {res['files_count']} documents "
                f"et {res['embedded']} passages ont été ajoutés à ma base de connaissances."
            )

        if action == "creer":
            if not chemin:
                return "Précisez le dossier ou le fichier source à empaqueter dans le disque .jrv."
            out = create_disc(chemin, disc_name=nom, description=desc)
            if player:
                player.write_log(f"DISQUE .JRV: Créé -> {out.name}")
                player.show_content("Disque .jrv créé", f"💿 Nouveau disque créé :\n{out}")
            return f"Le disque {out.name} a été créé sur votre Bureau."

        if action == "ejecter":
            target = nom or chemin
            if not target:
                return "Précisez le nom du disque .jrv à éjecter."
            res = eject_disc(target)
            if not res.get("ok"):
                return f"Impossible d'éjecter ce disque : {res.get('error')}"
            if player:
                player.write_log(f"DISQUE .JRV: '{res['slug']}' éjecté.")
            return f"Le disque {res['slug']} a été éjecté et retiré de ma base de données."

        return "Action non reconnue pour le gestionnaire de disques .jrv."

    except Exception as err:
        if player:
            try:
                player.write_log(f"SYS: disque_jrv erreur: {err}")
            except Exception:
                pass
        return f"Erreur lors de l'opération sur le disque .jrv : {err}"
