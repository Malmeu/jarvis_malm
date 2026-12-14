"""plugins/secure_academy_module.py — Mode vocal Secure Academy (Chargé d'agenda B2C).

Permet d'activer et de piloter directement par la voix le mode Secure Academy :
- Activation du mode Secure Academy (affichage tableau de bord sur le HUD).
- Consultation des scripts commerciaux (3 pôles : Linguistique/Civique TCF-TEF, ADVF, SSIAP 1, en FR/EN).
- Traitement des objections via la méthode Frisbee (Recevoir -> Traiter -> Renvoyer).
- Recherche ciblée dans les 8 modules du Manuel de formation (DISC 10 étapes, HubSpot/Ringover, grille 100 pts).
"""
from __future__ import annotations

from core import gemini

PLUGIN = {
    "name": "mode_secure_academy",
    "description": (
        "Active et pilote le mode vocal 'Secure Academy' (Secure Academy × COLLABL, Aubervilliers 93300, "
        "Chargé d'agenda B2C en appels à chaud : pôles Linguistique TCF/TEF/Civique, "
        "Services à la personne ADVF, Sécurité incendie SSIAP 1, trame 10 étapes DISC, "
        "méthode Frisbee, HubSpot et Ringover). Permet aussi de lancer une 'simulation_appel' en direct "
        "où JARVIS joue un prospect aléatoire à prospecter. À appeler dès que l'utilisateur dit : "
        "'active le mode secure academy', 'mode kebiche romaissa', 'mode sahli hanane', "
        "'simulation d'appel secure academy', 'enregistre la progression', "
        "'script secure academy', 'objection secure academy'. Ne PAS utiliser 'formation' pour une simulation d'appel."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {
                "type": "STRING",
                "description": (
                    "Action à effectuer : "
                    "'activer' pour activer le mode Secure Academy par la voix (défaut), "
                    "'mode_kebiche' pour activer le mode spécial Kebiche Romaissa (Secure Academy), "
                    "'mode_sahli' pour activer le mode spécial Sahli Hanane (Secure Academy), "
                    "'enregistrer_progression' pour sauvegarder la note (/20), points forts et axes d'amélioration d'une candidate, "
                    "'bilan_candidat' pour afficher l'évolution et l'historique d'une candidate, "
                    "'simulation_appel' pour lancer une simulation d'appel téléphonique en direct avec personnalité aléatoire, "
                    "'script' pour afficher un script commercial Secure Academy (TCF/TEF, ADVF, SSIAP 1, FR ou EN), "
                    "'objection' pour répondre à une objection B2C avec la méthode Frisbee, "
                    "'recherche' pour chercher dans les 8 modules du manuel Secure Academy (DISC, HubSpot, Ringover, évaluation)."
                ),
                "enum": [
                    "activer",
                    "mode_kebiche",
                    "mode_sahli",
                    "enregistrer_progression",
                    "bilan_candidat",
                    "simulation_appel",
                    "script",
                    "objection",
                    "recherche",
                ],
            },
            "candidat": {
                "type": "STRING",
                "description": "Optionnel (pour action='simulation_appel') : prénom du candidat qui prospecte.",
            },
            "langue": {
                "type": "STRING",
                "description": "Optionnel (pour action='simulation_appel') : 'fr' (défaut) ou 'en' (simulation en anglais).",
                "enum": ["fr", "en"],
            },
            "difficulte": {
                "type": "STRING",
                "description": "Optionnel (pour action='simulation_appel') : 'facile', 'normale' (défaut) ou 'difficile'.",
                "enum": ["facile", "normale", "difficile"],
            },
            "objection_ciblee": {
                "type": "STRING",
                "description": "Optionnel (pour action='simulation_appel') : objection précise à forcer pendant l'appel (ex: 'prix', 'trop loin').",
            },
            "pole": {
                "type": "STRING",
                "description": "Optionnel (pour action='script') : 'tcf', 'advf', 'ssiap', ou 'tous'.",
            },
            "query": {
                "type": "STRING",
                "description": "Optionnel (pour action='objection' ou 'recherche') : l'objection ou la question précise.",
            },
            "note": {
                "type": "NUMBER",
                "description": "Optionnel (pour action='enregistrer_progression') : note sur 20 obtenue par la candidate.",
            },
            "points_forts": {
                "type": "STRING",
                "description": "Optionnel (pour action='enregistrer_progression') : points forts séparés par des virgules.",
            },
            "points_faibles": {
                "type": "STRING",
                "description": "Optionnel (pour action='enregistrer_progression') : axes à améliorer séparés par des virgules.",
            },
            "objectif_suivant": {
                "type": "STRING",
                "description": "Optionnel (pour action='enregistrer_progression') : priorité pour la prochaine session.",
            },
        },
        "required": ["action"],
    },
}


def _search_secure_academy_rag(query: str, k: int = 5) -> str:
    """Interroge la base RAG locale sur le manuel Secure Academy."""
    try:
        from memory import knowledge
        hits = knowledge.search(query, k=k)
        sa_hits = [h for h in hits if "secure_academy" in h.get("path", "").lower()
                   or "secure academy" in h.get("text", "").lower()]
        chosen = sa_hits or hits
        if not chosen:
            return ""
        parts = []
        for h in chosen[:4]:
            heading = h.get("heading") or h.get("path", "")
            parts.append(f"[{heading}]\n{h.get('text', '').strip()}")
        return "\n\n".join(parts)
    except Exception as e:
        print(f"[secure_academy_module] Erreur RAG: {e}")
        return ""


def _activate_in_memory() -> None:
    try:
        from memory.memory_manager import update_memory
        update_memory({
            "projects": {
                "active_module": "Secure Academy (COLLABL)",
            },
            "notes": {
                "secure_academy_module_status": "actif",
            },
        })
    except Exception as e:
        print(f"[secure_academy_module] Erreur memory_manager: {e}")


def run(parameters: dict, player=None, session_memory=None) -> str:
    """Point d'entrée du plugin mode_secure_academy."""
    params = parameters or {}
    action = str(params.get("action") or "activer").strip().lower()
    candidat = str(params.get("candidat") or "").strip()
    langue = str(params.get("langue") or "fr").strip()
    difficulte = str(params.get("difficulte") or "normale").strip()
    objection_ciblee = str(params.get("objection_ciblee") or "").strip()
    pole = str(params.get("pole") or "").strip()
    query = str(params.get("query") or "").strip()

    try:
        from plugins._module_transcript import start_module_session, ensure_module_session, append_event
        from plugins import _candidate_progress as cp

        if action in ("mode_kebiche", "mode_sahli"):
            slug = "kebiche_romaissa" if action == "mode_kebiche" else "sahli_hanane"
            meta = cp.CANDIDATES[slug]
            _activate_in_memory()
            folder = start_module_session(
                meta["folder_prefix"],
                f"Mode Candidate {meta['full_name']} — Secure Academy × COLLABL",
            )
            data, evo, _ = cp.activate_candidate_session(slug, folder)
            append_event(
                f"Activation {meta['badge']} | Session n°{evo['session_count']} | "
                f"Dernière note: {evo['last_score']}/20 ({evo['trend']})"
            )
            hud_card = cp.format_candidate_hud(data, evo, folder_name=folder.name)
            if player:
                player.write_log(f"SECURE ACADEMY [{meta['full_name']}]: Session #{evo['session_count']} -> {folder.name}")
                player.show_content(f"Secure Academy — {meta['full_name']}", hud_card)

            if evo["eval_count"] == 0:
                return (
                    f"Mode {meta['full_name']} activé sur Secure Academy. Le dossier {folder.name} a été créé sur le Bureau. "
                    "C'est sa première session enregistrée : je suis prêt à l'évaluer et à mémoriser sa progression."
                )
            weak_txt = ", ".join(evo["last_weaknesses"]) or "fluidité générale"
            return (
                f"Mode {meta['full_name']} activé sur Secure Academy, dossier {folder.name} créé sur le Bureau. "
                f"Session numéro {evo['session_count']} : lors de sa dernière évaluation, elle a obtenu {evo['last_score']} sur 20 "
                f"({evo['trend']}). Axes prioritaires à travailler aujourd'hui : {weak_txt}."
            )

        if action == "enregistrer_progression":
            slug = cp.resolve_candidate_slug(candidat) or cp.get_active_candidate_slug()
            if not slug:
                return "Précisez s'il s'agit de Kebiche Romaissa ou de Sahli Hanane avant d'enregistrer la progression."
            raw_note = params.get("note")
            if raw_note is None:
                return "Indiquez la note sur 20 à enregistrer pour la candidate."
            pf = [x.strip() for x in str(params.get("points_forts") or "").split(",") if x.strip()]
            pa = [x.strip() for x in str(params.get("points_faibles") or "").split(",") if x.strip()]
            obj = str(params.get("objectif_suivant") or "").strip()
            data, evo = cp.record_candidate_evaluation(
                slug, score_20=float(raw_note), strengths=pf, weaknesses=pa, next_focus=obj,
            )
            ensure_module_session(cp.CANDIDATES[slug]["folder_prefix"], f"Suivi {data['full_name']}")
            append_event(f"Évaluation enregistrée : {evo['last_score']}/20 ({evo['trend']}) | Axes: {', '.join(pa)}")
            hud_card = cp.format_candidate_hud(data, evo)
            if player:
                player.write_log(f"PROGRESSION {data['full_name']}: {evo['last_score']}/20 ({evo['trend']})")
                player.show_content(f"Progression — {data['full_name']}", hud_card)
            return (
                f"Progression de {data['full_name']} enregistrée : {evo['last_score']} sur 20 ({evo['trend']}). "
                f"Sa moyenne est maintenant de {evo['avg_score']} sur 20."
            )

        if action == "bilan_candidat":
            slug = cp.resolve_candidate_slug(candidat) or cp.get_active_candidate_slug()
            if not slug:
                return "Précisez s'il s'agit de Kebiche Romaissa ou de Sahli Hanane."
            data = cp.load_candidate_data(slug)
            evo = cp.compute_evolution_summary(data)
            hud_card = cp.format_candidate_hud(data, evo)
            if player:
                player.show_content(f"Bilan — {data['full_name']}", hud_card)
            if evo["eval_count"] == 0:
                return f"{data['full_name']} n'a pas encore d'évaluation enregistrée sur Secure Academy."
            return (
                f"Bilan de {data['full_name']} sur Secure Academy : {evo['eval_count']} évaluation(s), "
                f"dernière note {evo['last_score']} sur 20 ({evo['trend']}), meilleure note {evo['best_score']} sur 20."
            )

        if action == "simulation_appel":
            from plugins._call_simulator import build_call_simulation
            cand_slug = cp.resolve_candidate_slug(candidat) or cp.get_active_candidate_slug()
            cand_meta = cp.CANDIDATES.get(cand_slug) if cand_slug else None
            eff_candidat = cand_meta["full_name"] if cand_meta else candidat

            evo_prompt = ""
            if cand_meta:
                cand_data = cp.load_candidate_data(cand_slug)
                cand_evo = cp.compute_evolution_summary(cand_data)
                if not objection_ciblee and cand_evo["last_weaknesses"]:
                    objection_ciblee = cand_evo["last_weaknesses"][0]
                evo_prompt = (
                    f"\n\n[SUIVI PROGRESSION {cand_meta['full_name'].upper()}] :\n"
                    f"- Sessions : {cand_evo['session_count']} | Dernière note : {cand_evo['last_score']}/20 ({cand_evo['trend']})\n"
                    f"- Axes faibles à tester en priorité : {', '.join(cand_evo['last_weaknesses']) or 'Accroche & closing'}\n"
                    f"- Objectif du jour : {cand_evo['next_focus'] or 'Progresser sur la grille 100 pts Secure Academy'}\n"
                    "- À la fin du débriefing, appelle `mode_secure_academy` avec action='enregistrer_progression' "
                    f"et candidat='{cand_meta['full_name']}' pour sauvegarder sa nouvelle note, ses points forts et ses axes faibles."
                )

            sim = build_call_simulation(
                "Secure_Academy", candidat=eff_candidat, langue=langue,
                difficulte=difficulte, objection_ciblee=objection_ciblee,
            )
            folder_prefix = cand_meta["folder_prefix"] if cand_meta else "Secure_Academy_Simulation"
            folder = start_module_session(
                folder_prefix,
                f"Simulation d'appel Secure Academy ({sim['difficulte']}, {sim['langue']}) — Candidate: {eff_candidat or 'Non précisé'} — Prospect: {sim['prospect_nom']} ({sim['temperament']})",
                record_audio=True,
            )
            if cand_slug:
                cp.activate_candidate_session(cand_slug, folder)
            append_event(
                f"Simulation démarrée — Candidat: {eff_candidat or 'Non précisé'} | "
                f"Prospect: {sim['prospect_nom']} | Tempérament: {sim['temperament']} | "
                f"Difficulté: {sim['difficulte']} | Langue: {sim['langue']}"
            )
            if player:
                player.write_log(f"SECURE ACADEMY SIMULATION ({sim['difficulte']}/{sim['langue']}): {sim['prospect_nom']} -> {folder.name}")
                player.show_content(f"Simulation d'appel — {eff_candidat or 'Secure Academy'}", sim["hud_card"] + f"\n\n📁 Bureau : {folder.name}/")
            return sim["jarvis_prompt"] + evo_prompt

        if action == "activer":
            _activate_in_memory()
            folder = start_module_session("Secure_Academy", "Secure Academy × COLLABL (B2C)")
            append_event("Activation du mode Secure Academy")
            hud_text = (
                "🎯 MODE SECURE ACADEMY — ACTIF\n"
                "=============================================\n\n"
                f"📁 Transcription Bureau : {folder.name}/transcription.md\n"
                "🏫 École : Secure Academy — 70 av. Victor-Hugo, 93300 Aubervilliers\n"
                "📞 Activité : Chargé(e) d'agenda B2C (Appels à chaud / Inbound)\n"
                "🎯 Objectif : Entretien d'information gratuit & sans engagement\n\n"
                "📚 LES 3 PÔLES DE FORMATION :\n"
                "  1. Linguistique & Civique : TCF, TEF, examen civique (préfecture, naturalisation)\n"
                "  2. Services à la personne : Titre professionnel ADVF\n"
                "  3. Sécurité incendie : SSIAP 1 (+ secourisme SST)\n\n"
                "🧭 MÉTHODES CLÉS :\n"
                "  • Trame en 10 étapes (DISC) | Scripts FR & EN\n"
                "  • Objections : Méthode Frisbee (Recevoir → Traiter → Renvoyer)\n"
                "  • Outils : HubSpot & Ringover | Évaluation sur 100 pts\n\n"
                "🗣️ COMMANDES VOCALES :\n"
                "  • « Montre le script Secure Academy [TCF / ADVF / SSIAP] »\n"
                "  • « Objection Secure Academy : [phrase du prospect] »\n"
                "  • « Explique la trame DISC 10 étapes Secure Academy »"
            )
            if player:
                player.write_log(f"SECURE ACADEMY: Mode activé ✓ ({folder.name})")
                player.show_content("Mode Secure Academy", hud_text)

            return (
                f"Le mode Secure Academy est activé et le dossier {folder.name} a été créé sur votre Bureau "
                "pour enregistrer la transcription. J'ai chargé les 8 modules du manuel B2C, "
                "les 3 pôles TCF, ADVF et SSIAP 1, la trame DISC et la méthode Frisbee."
            )

        ensure_module_session("Secure_Academy", "Secure Academy × COLLABL (B2C)")
        append_event(f"Action Secure Academy: {action} ({pole or query or 'général'})")

        if action == "script":
            q = f"Module 5 scripts commerciaux {pole} {query}".strip()
            context = _search_secure_academy_rag(q, k=5)
            if not context:
                return "Je n'ai pas trouvé ce script dans la documentation Secure Academy."

            summary = gemini.text(
                f"En 2 phrases courtes en français, résume l'accroche et l'objectif du script demandé "
                f"({pole or 'général'}) d'après ces extraits Secure Academy :\n{context[:2500]}",
                tier=gemini.FAST,
                timeout_ms=6000,
            ) or "Voici le script commercial Secure Academy affiché sur votre écran."

            if player:
                player.write_log(f"SECURE ACADEMY: Script {pole or 'B2C'}")
                player.show_content(f"Secure Academy — Script {pole or 'B2C'}", context[:4000])
            return summary

        if action == "objection":
            q = f"Module 6 traitement objections Frisbee {query}".strip()
            context = _search_secure_academy_rag(q, k=5)
            if not context:
                return "Je n'ai pas trouvé cette objection dans le manuel Secure Academy."

            answer = gemini.text(
                f"En tant que coach Secure Academy (méthode Frisbee : Recevoir -> Traiter -> Renvoyer), "
                f"donne en français la réponse orale exacte et concise (2 à 3 phrases) à l'objection '{query}' "
                f"d'après ces extraits :\n\n{context[:3000]}",
                tier=gemini.FAST,
                timeout_ms=6000,
            ) or "Voici la réponse Frisbee issue du manuel Secure Academy sur votre écran."

            if player:
                player.write_log(f"SECURE ACADEMY: Objection '{query[:30]}'")
                player.show_content("Secure Academy — Objection Frisbee", context[:4000])
            return answer

        # action == "recherche"
        q = query or pole or "Secure Academy manuel formation"
        context = _search_secure_academy_rag(q, k=5)
        if not context:
            return f"Aucun passage trouvé sur '{q}' dans la documentation Secure Academy."

        answer = gemini.text(
            f"Réponds en français de façon précise et opérationnelle (2 à 3 phrases max) à la question '{q}' "
            f"en te basant uniquement sur ces extraits du Manuel de formation Secure Academy × COLLABL :\n\n{context[:3000]}",
            tier=gemini.FAST,
            timeout_ms=6000,
        ) or "Voici les passages pertinents du manuel Secure Academy affichés sur votre écran."

        if player:
            player.write_log(f"SECURE ACADEMY: Recherche '{q[:30]}'")
            player.show_content(f"Secure Academy — {q[:28]}", context[:4000])
        return answer

    except Exception as err:
        if player:
            try:
                player.write_log(f"SYS: mode_secure_academy erreur: {err}")
            except Exception:
                pass
        return f"Une erreur est survenue dans le mode Secure Academy : {err}"
