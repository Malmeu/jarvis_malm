"""plugins/live_copilot.py — Mode « Souffleur silencieux » (Live Call Copilot).

Pendant un vrai appel téléphonique, JARVIS écoute sans parler à voix haute
dans le haut-parleur et affiche instantanément sur le HUD :
- Les réponses exactes aux objections (méthode Frisbee, ACRR ou GRAAD).
- Les alertes immédiates de conformité (ex: terme interdit 'mandaté par l'ANDPC').
- Les fiches produit rapides (quotas 2026, TCF/TEF, ADVF, SSIAP 1, CQP APS).
"""
from __future__ import annotations

import threading
import time
from typing import Optional

from core import gemini

PLUGIN = {
    "name": "souffleur_silencieux",
    "description": (
        "Active ou arrête le mode 'Souffleur silencieux' (Live Call Copilot). "
        "Pendant un vrai appel téléphonique, JARVIS reste muet au haut-parleur mais écoute "
        "en direct et affiche instantanément sur le HUD les réponses aux objections, les scripts "
        "et les alertes de conformité. À appeler quand l'utilisateur dit : 'active le souffleur', "
        "'mode souffleur silencieux', 'aide-moi en silence pendant l'appel', ou 'arrête le souffleur'."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {
                "type": "STRING",
                "description": "'activer' pour démarrer le souffleur silencieux, 'arreter' pour le couper, 'statut' pour savoir s'il est actif.",
                "enum": ["activer", "arreter", "statut"],
            },
            "module": {
                "type": "STRING",
                "description": "Optionnel : 'GRAAD', 'Secure_Academy', 'Illico' ou 'auto' (défaut).",
                "enum": ["auto", "GRAAD", "Secure_Academy", "Illico"],
            },
        },
        "required": ["action"],
    },
}

_lock = threading.RLock()
_active: bool = False
_module: str = "auto"
_last_trigger_ts: float = 0.0


def is_active() -> bool:
    return _active


def get_module() -> str:
    return _module


def set_state(active: bool, module: str = "auto") -> None:
    global _active, _module
    with _lock:
        _active = bool(active)
        if module:
            _module = module


def _check_compliance_alert(text_low: str) -> Optional[str]:
    """Détection instantanée sans latence des fautes critiques de conformité."""
    if "mandate par l'andpc" in text_low or "mandaté par l'andpc" in text_low or "mandate par les odpc" in text_low:
        return "⚠️ ALERTE DÉCOM GRAAD : Ne dites JAMAIS « mandaté par l'ANDPC » ! Dites : « Mandaté par les organismes agréés par l'ANDPC »."
    if "nous sommes l'andpc" in text_low or "je suis de l'andpc" in text_low:
        return "⚠️ ALERTE DÉCOM GRAAD : Ne jamais se présenter comme l'ANDPC ! Précisez : « Organisme enregistré n° 9463 / cabinet administratif »."
    if "mot de passe" in text_low or "code sms" in text_low:
        return "⚠️ ALERTE DÉCOM : Ne jamais demander les identifiants, mot de passe ou code SMS du praticien !"
    if "garantit un emploi" in text_low or "embauche garantie" in text_low:
        return "⚠️ ALERTE CONFORMITÉ : Ne jamais promettre une embauche garantie !"
    return None


def _looks_like_question_or_objection(text: str) -> bool:
    t = text.lower()
    triggers = (
        "pas le temps", "occupé", "occupe", "consultation", "tournée", "rappeler",
        "cher", "prix", "payant", "coût", "cout", "combien", "budget", "financement", "cpf", "france travail", "pôle emploi",
        "qui êtes-vous", "qui etes", "vous êtes qui", "andpc", "fermer", "sert à rien",
        "envoyez", "mail", "email", "réfléchir", "reflechir", "loin", "courneuve", "aubervilliers",
        "quota", "heure", "tcf", "tef", "civique", "advf", "ssiap", "cqp", "aps", "tfp", "sst",
        "durée", "duree", "horaire", "date", "diplôme", "diplome", "entreprise", "travail",
        "rdv", "rendez-vous", "prérequis", "prerequis", "mandaté", "mandate", "mot de passe", "embauche", "?",
    )
    return any(k in t for k in triggers)


def suggest_for_text(msg: str, module: str = "Illico", on_result=None) -> None:
    """Analyse une phrase de transcription en direct et produit une suggestion via `on_result(kind, heard, reply)`."""
    global _last_trigger_ts
    msg = (msg or "").strip()
    if not msg or not on_result:
        return
    low = msg.lower()

    # 1. Alerte conformité instantanée (0 ms)
    alert = _check_compliance_alert(low)
    if alert:
        on_result("alert", msg, alert)
        return

    # 2. Filtrer les phrases anodines et éviter de spammer (< 2.5s)
    if not _looks_like_question_or_objection(msg):
        return
    now = time.monotonic()
    if now - _last_trigger_ts < 2.5:
        return
    _last_trigger_ts = now

    def _work():
        try:
            from memory import knowledge
            hits = knowledge.search(f"{module} {msg}", k=4)
            mod_low = module.lower()
            mod_hits = [h for h in hits if mod_low in h.get("path", "").lower()]
            chosen = mod_hits or hits
            context = "\n".join(f"- {h.get('text', '')[:500]}" for h in chosen[:3])
            mod_hint = f"Module actif : {module}." if module != "auto" else "Adapte au contexte (Illico, GRAAD ou Secure Academy)."
            reply = gemini.text(
                f"Tu es un coach souffleur en direct pour un téléconseiller au téléphone.\n"
                f"{mod_hint}\n"
                f"Phrase entendue pendant l'appel : « {msg} »\n"
                f"Base de connaissances :\n{context}\n\n"
                "Donne UNIQUEMENT la phrase exacte prête à être lue à voix haute par le conseiller "
                "(2 phrases max, directe, percutante, avec la méthode adaptée : ACRR pour Illico / Frisbee / GRAAD).",
                tier=gemini.FAST,
                timeout_ms=5000,
            )
            if reply:
                on_result("suggestion", msg, reply.strip())
        except Exception as e:
            print(f"[live_copilot] Erreur: {e}")

    threading.Thread(target=_work, daemon=True, name="jarvis-live-copilot").start()


def on_utterance(text: str, player=None) -> None:
    """Appelé en arrière-plan depuis main.py sur chaque phrase captée."""
    if not _active or not text.strip():
        return

    def _deliver(kind: str, heard: str, reply: str) -> None:
        if not (player and _active):
            return
        if kind == "alert":
            player.write_log(f"SOUFFLEUR ALERTE: {reply}")
            if hasattr(player, "show_copilot"):
                player.show_copilot("alert", heard, reply)
            else:
                player.show_content("🚨 ALERTE CONFORMITÉ EN DIRECT", reply)
        else:
            player.write_log(f"💡 SOUFFLEUR: Réponse prête pour « {heard[:35]} »")
            if hasattr(player, "show_copilot"):
                player.show_copilot("suggestion", heard, reply)
            else:
                player.show_content(
                    "🤫 SOUFFLEUR SILENCIEUX — RÉPONSE PRÊTE",
                    f"🗣️ ENTENDU :\n« {heard} »\n\n💬 À DIRE MAINTENANT :\n{reply}",
                )

    suggest_for_text(text, module=_module, on_result=_deliver)


def run(parameters: dict, player=None, session_memory=None) -> str:
    """Point d'entrée du plugin souffleur_silencieux."""
    params = parameters or {}
    action = str(params.get("action") or "activer").strip().lower()
    module = str(params.get("module") or "auto").strip()

    if action == "arreter":
        set_state(False)
        if player:
            player.write_log("SOUFFLEUR: Mode souffleur silencieux arrêté.")
        return "Le mode souffleur silencieux est arrêté. Je reprends la parole normalement."

    if action == "statut":
        if _active:
            return f"Le souffleur silencieux est actif (module : {_module})."
        return "Le souffleur silencieux est désactivé."

    set_state(True, module=module)
    if player:
        player.write_log(f"SOUFFLEUR: Mode silencieux activé ✓ (module: {module})")
        player.show_content(
            "🤫 Souffleur Silencieux Actif",
            f"• JARVIS est maintenant MUET au haut-parleur.\n"
            f"• Module ciblé : {module}\n"
            "• Chaque objection ou alerte conformité détectée pendant votre appel "
            "affichera la réponse exacte sur cet écran.",
        )
    return (
        "Mode souffleur silencieux activé. Je reste muet au haut-parleur et j'afficherai "
        "vos réponses sur l'écran pendant l'appel."
    )
