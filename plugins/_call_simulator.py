"""plugins/_call_simulator.py — Générateur de personnalités aléatoires pour les simulations d'appel.

À chaque simulation d'appel (GRAAD, Secure Academy, Illico), tire au sort une
personnalité complète de prospect (identité, tempérament, situation, objections
spécifiques au module, phrase de décrochage) afin que JARVIS se fasse prospecter
de façon réaliste et imprévisible par le candidat.
"""
from __future__ import annotations

import random
from typing import Any

_ACTIVE_SIMULATION: str = ""


def set_simulation_active(label: str) -> None:
    global _ACTIVE_SIMULATION
    _ACTIVE_SIMULATION = (label or "").strip()


def get_simulation_active() -> str:
    return _ACTIVE_SIMULATION

_TEMPERAMENTS = [
    {
        "nom": "Pressé et impatient",
        "style": "Parle vite, coupe parfois la parole, regarde sa montre, veut savoir en 15 secondes pourquoi on l'appelle.",
        "ton": "Sec au début mais peut s'ouvrir si le candidat est concis et structuré.",
    },
    {
        "nom": "Méfiant et sceptique",
        "style": "Pense que c'est du démarchage abusif ou une arnaque. Pose des questions pièges sur l'identité de l'organisme.",
        "ton": "Froid et sur la défensive, exige des preuves et de la transparence.",
    },
    {
        "nom": "Chaleureux mais dispersé",
        "style": "Très poli et bavard, part facilement sur des anecdotes personnelles. Laisse le candidat parler mais digresse.",
        "ton": "Amical, souriant à l'oral, a besoin que le candidat garde le contrôle de l'appel.",
    },
    {
        "nom": "Hésitant et anxieux",
        "style": "A peur de s'engager, doute de sa légitimité ou du temps nécessaire, demande beaucoup à être rassuré.",
        "ton": "Doux, indécis, cherche de la réassurance humaine sans pression.",
    },
    {
        "nom": "Exigeant et analytique",
        "style": "Pose des questions très précises sur la durée, les diplômes, le financement, les dates et les prérequis.",
        "ton": "Calme, factuel, ne se contente pas de réponses floues.",
    },
    {
        "nom": "Distrait / En plein déplacement",
        "style": "Est dans sa voiture ou entre deux tâches, entend parfois mal ou demande de répéter.",
        "ton": "Un peu ailleurs, accepte l'échange si le candidat capte vite son attention.",
    },
]

_PROSPECTS_GRAAD = [
    ("Dr. Julien Moreau", "Médecin Généraliste", "Il vous reste 14h sur votre quota 2026 (21h/an). Vous avez déjà fait une formation en présentiel cette année.", [
        "Je suis en consultation là, je n'ai vraiment pas le temps.",
        "Vous êtes l'ANDPC ou un organisme de formation ?",
        "Le DPC va fermer cette année, ça ne sert plus à rien non ?",
    ]),
    ("Claire Lefèvre", "Infirmière Libérale (IDEL)", "Installée depuis 2 ans (attention : pas le droit au certificat de décès). Vous n'avez pas encore utilisé vos 14h DPC 2026.", [
        "Je suis en pleine tournée de soins, rappelez-moi une autre fois.",
        "On m'appelle déjà toutes les semaines pour le DPC.",
        "Est-ce que je dois avancer l'argent ?",
    ]),
    ("Dr. Karim Benali", "Chirurgien-Dentiste", "Quota 18h/an. Vous avez un vieux compte agencedpc.fr dont vous avez oublié le mot de passe.", [
        "Envoyez-moi un mail, je regarderai quand j'aurai le temps.",
        "Je préfère choisir mes formations moi-même avec mon organisme habituel.",
        "C'est obligatoire ou facultatif cette certification périodique ?",
    ]),
    ("Sophie Bernard", "Kinésithérapeute libérale", "Quota 14h/an. Pense avoir déjà validé toutes ses heures mais n'a fait que de la formation continue sans EPP.", [
        "J'ai déjà fait tout ce qu'il fallait cette année.",
        "Pourquoi vous me demandez de me connecter à mon espace ?",
        "Je ne veux pas faire du e-learning, je préfère le présentiel.",
    ]),
    ("Marc-Antoine Dupuis", "Pharmacien titulaire", "Quota 18h/an. Très sollicité par téléphone, un secrétaire filtre parfois au début ou vous décrochez directement.", [
        "C'est à quel sujet exactement ?",
        "Je n'ai pas d'ordinateur devant moi maintenant.",
        "Combien de temps ça dure vos formations ?",
    ]),
]

_PROSPECTS_SECURE_ACADEMY = [
    ("Amine Khelifi", "Salarié en entrepôt (34 ans)", "Pôle Sécurité incendie (SSIAP 1). Souhaite se reconvertir mais hésite à se déplacer à Aubervilliers.", [
        "C'est payant votre rendez-vous ou la formation ? J'ai pas les moyens.",
        "Aubervilliers c'est un peu loin de chez moi, je peux faire en ligne ?",
        "Est-ce que vous garantissez un emploi à la sortie ?",
    ]),
    ("Nadia Mansouri", "En démarche de naturalisation (29 ans)", "Pôle Linguistique & Civique (TCF / Examen civique). Stressée par l'échéance de son dossier en préfecture.", [
        "Je n'ai pas le temps de venir cette semaine, je travaille.",
        "C'est quoi la différence entre le TCF et l'examen civique ?",
        "Je veux réfléchir et en parler à mon mari avant de bloquer un rendez-vous.",
    ]),
    ("Fatou Diallo", "Auxiliaire de vie informelle (41 ans)", "Pôle Services à la personne (Titre professionnel ADVF). Veut un vrai diplôme mais manque de confiance.", [
        "Je n'ai jamais fait de grande formation, j'ai peur que ce soit trop dur.",
        "Comment on finance ça ? Je suis inscrite à France Travail.",
        "Pourquoi je dois venir sur place à l'école juste pour des informations ?",
    ]),
    ("Thomas Garnier", "Demandeur d'emploi (25 ans)", "Pôle Sécurité incendie (SSIAP 1). A rempli plusieurs formulaires en ligne et ne se souvient plus de celui de Secure Academy.", [
        "J'ai rempli plein de formulaires, vous êtes quelle école déjà ?",
        "Vous pouvez juste m'envoyer le programme et les prix par mail ?",
        "J'ai déjà un autre rendez-vous avec un autre centre.",
    ]),
]

_PROSPECTS_ILLICO = [
    ("Yassine Bouzid", "Candidat sécurité (27 ans, Saint-Denis)", "A rempli le formulaire en ligne pour le SSIAP. Veut travailler rapidement dans la sécurité incendie.", [
        "Pourquoi je dois passer 20 minutes à l'école à La Courneuve ?",
        "La formation dure combien de temps et combien ça coûte ?",
        "Est-ce qu'il y a des entreprises partenaires qui recrutent juste après ?",
    ]),
    ("Kévin Laurent", "Candidat CQP APS / TFP (31 ans, Créteil)", "Intéressé par la sécurité privée mais trouve La Courneuve un peu loin depuis le 94.", [
        "La Courneuve c'est loin pour moi, vous avez pas un autre centre ?",
        "Je suis occupé là, on peut pas faire l'inscription directement par téléphone ?",
        "J'ai pas de diplôme avant, est-ce que je suis accepté ?",
    ]),
    ("Moussa Traoré", "Candidat en reconversion (38 ans, Paris 19e)", "A vu l'annonce en ligne, hésite entre SSIAP et CQP APS. A besoin d'être guidé.", [
        "C'est quoi la différence entre SSIAP et CQP APS ?",
        "Je dois payer quelque chose le jour du rendez-vous ?",
        "Rappelez-moi la semaine prochaine, je suis pas sûr de mes disponibilités.",
    ]),
]


def build_call_simulation(
    module_key: str,
    candidat: str = "",
    langue: str = "fr",
    difficulte: str = "normale",
    objection_ciblee: str = "",
) -> dict[str, Any]:
    """Tire au sort une personnalité et construit les instructions de jeu de rôle pour JARVIS."""
    diff = (difficulte or "normale").strip().lower()
    lang = (langue or "fr").strip().lower()
    is_en = lang.startswith("en") or "anglais" in lang

    if diff in ("difficile", "hard", "expert"):
        hard_pool = [t for t in _TEMPERAMENTS if t["nom"] in ("Pressé et impatient", "Méfiant et sceptique", "Exigeant et analytique")]
        temp = random.choice(hard_pool or _TEMPERAMENTS)
        n_obj = 3
        diff_label = "Difficile"
    elif diff in ("facile", "easy", "debutant"):
        easy_pool = [t for t in _TEMPERAMENTS if t["nom"] in ("Chaleureux mais dispersé", "Hésitant et anxieux")]
        temp = random.choice(easy_pool or _TEMPERAMENTS)
        n_obj = 1
        diff_label = "Facile"
    else:
        temp = random.choice(_TEMPERAMENTS)
        n_obj = 2
        diff_label = "Normale"

    secr_barrage = (random.random() < (0.50 if diff_label == "Difficile" else 0.25))

    mod = module_key.lower()
    if "graad" in mod or "dpc" in mod:
        nom, metier, situation, objections = random.choice(_PROSPECTS_GRAAD)
        module_label = "GRAAD"
        if is_en:
            accroche_depart = f'"Doctor {nom} office, hello?"' if secr_barrage else '"Hello? Yes, speaking?"'
        else:
            accroche_depart = (
                f"« Cabinet du {nom}, bonjour, secrétariat à l'appareil ? »"
                if secr_barrage
                else "« Allô ? Oui, bonjour ? »"
            )
    elif "secure" in mod:
        nom, metier, situation, objections = random.choice(_PROSPECTS_SECURE_ACADEMY)
        module_label = "Secure_Academy"
        secr_barrage = False
        accroche_depart = '"Hello? Yes, who is calling?"' if is_en else "« Allô ? Oui, c'est qui ? »"
    else:
        nom, metier, situation, objections = random.choice(_PROSPECTS_ILLICO)
        module_label = "Illico"
        secr_barrage = False
        accroche_depart = '"Hello? Yes, good morning?"' if is_en else "« Allô ? Oui bonjour ? »"

    set_simulation_active(f"SIMULATION D'APPEL ({module_label.replace('_', ' ').upper()})")

    # Sélectionner les objections + intégrer l'objection ciblée si fournie
    chosen_obj = random.sample(objections, k=min(n_obj, len(objections)))
    obj_target = (objection_ciblee or "").strip()
    if obj_target:
        chosen_obj = [f"[OBJECTION CIBLÉE À FORCER] : {obj_target}"] + chosen_obj[: max(1, n_obj - 1)]

    candidat_txt = candidat.strip() or "le candidat"

    vision_active = False
    try:
        from plugins import vision_tracker
        vision_active = vision_tracker.is_running()
        if vision_active:
            vision_tracker.reset_emotion_history()
    except Exception:
        vision_active = False

    vision_hud_line = (
        "\n👁️ Caméra & Émotions : ACTIVES (suivi du candidat jumelé à la simulation)\n"
        if vision_active
        else "\n👁️ Caméra & Émotions : OFF (cliquez sur 'VISION & ÉMOTIONS' pour analyser le candidat)\n"
    )
    vision_prompt_note = (
        "\n4. Le suivi émotionnel par webcam est ACTIF pendant cet appel : lors du débriefing final, "
        "si pertinent, appelle `suivi_webcam_emotions` (action='statut' ou 'analyser_emotion') pour "
        "intégrer l'attitude et le stress/aisance du candidat dans ton évaluation.\n"
        if vision_active
        else ""
    )

    lang_label = "Anglais (EN)" if is_en else "Français (FR)"
    hud_card = (
        f"🎙️ SIMULATION D'APPEL EN DIRECT — {module_label.upper()}\n"
        "=============================================\n\n"
        f"👤 Prospect (joué par JARVIS) : {nom}\n"
        f"💼 Profil : {metier}\n"
        f"🎭 Tempérament aléatoire : {temp['nom']}\n"
        f"⚙️ Difficulté : {diff_label} | 🌐 Langue : {lang_label}\n"
        f"🗣️ Comportement : {temp['style']}\n"
        f"🎧 Candidat qui prospecte : {candidat_txt}\n"
        f"{vision_hud_line}\n"
        f"📌 Situation cachée :\n  {situation}\n\n"
        "🚧 Objections prévues à glisser pendant l'appel :\n"
        + "\n".join(f"  • « {o} »" for o in chosen_obj)
        + "\n\n🎙️ Audio enregistré : audio_simulation.wav\n"
        + "⏹️ Dites « Fin de simulation » à tout moment pour obtenir le débriefing et la note /20."
    )

    lang_rule = (
        "LANGUE DE L'APPEL : Tu parles EXCLUSIVEMENT EN ANGLAIS pendant toute la simulation d'appel (traduis tes réactions et objections en anglais naturel).\n"
        if is_en
        else "LANGUE DE L'APPEL : Français.\n"
    )
    diff_rule = (
        "NIVEAU DIFFICILE : Sois très coriace, presse le candidat, enchaîne les objections sans lui faire de cadeau s'il hésite.\n"
        if diff_label == "Difficile"
        else ""
    )

    jarvis_prompt = (
        f"[SIMULATION_APPEL_EN_DIRECT | MODULE={module_label}]\n"
        f"IMPORTANT : NE PAS appeler l'outil `formation`. Ceci est un jeu de rôle téléphonique en direct.\n"
        f"Tu joues EXCLUSIVEMENT le rôle du prospect au téléphone qui se fait prospecter par {candidat_txt}.\n"
        f"{lang_rule}{diff_rule}"
        f"Ton identité : {nom} ({metier}).\n"
        f"Ta personnalité aléatoire : {temp['nom']} — {temp['style']} Ton : {temp['ton']}.\n"
        f"Ta situation : {situation}\n"
        f"Tes objections à placer naturellement pendant la conversation (pas toutes en même temps) : "
        f"{' | '.join(chosen_obj)}.\n"
        f"Règles absolues :\n"
        f"1. Reste 100% dans ton personnage de prospect. Ne donne PAS de conseils de coach tant que l'appel dure.\n"
        f"2. Adapte ton ouverture : accepte le RDV ou la suite uniquement si le candidat traite bien tes objections et te met en confiance.\n"
        f"3. Dès que l'utilisateur dit 'fin de simulation' ou 'stop simulation', sors du rôle et fais un débriefing STRICT et EXIGEANT avec une note sur 20 :\n"
        f"   - BARÈME STRICT (pas de complaisance) : une prestation moyenne/hésitante vaut entre 8/20 et 12/20. "
        f"N'attribue 16/20 à 20/20 QUE si l'appel est irréprochable ou parfait.\n"
        f"   - Pénalités concrètes : accroche robotique ou hésitante (-2 à -3 pts), qualification incomplète (-3 pts), "
        f"objection mal traitée ou esquivée (-3 à -4 pts), perte de contrôle ou RDV non verrouillé (-3 pts).\n"
        f"   - Faute de conformité / terme interdit (ex: 'mandaté par l\\'ANDPC', oubli de clarification d'identité/enregistrement, promesse d'embauche) = note plafonnée à 9/20.\n"
        f"   - Justifie la note en citant précisément les erreurs commises, puis donne 1 à 2 axes d'amélioration concrets.\n"
        f"{vision_prompt_note}"
        f"Commence MAINTENANT en décrochant le téléphone exactement par : {accroche_depart}"
    )

    return {
        "module_label": module_label,
        "prospect_nom": nom,
        "prospect_metier": metier,
        "temperament": temp["nom"],
        "difficulte": diff_label,
        "langue": lang_label,
        "hud_card": hud_card,
        "jarvis_prompt": jarvis_prompt,
    }
