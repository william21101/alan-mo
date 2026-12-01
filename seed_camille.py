"""Seed a longitudinal health history for Camille Martin from the team's FigJam story.

Run once to overwrite state.json with Camille's pre-diagnosis history:

    python3 seed_camille.py

Also imported by agent.py so fresh/container deployments start with Camille's
longitudinal memory already populated (in English or French, with identical IDs).

Story source (FigJam board):
- Camille, 34, project manager, insured by Alan through her employer.
- Changed doctors twice in three years and sees several specialists, so nobody
  holds her full story ("Every new doctor, I start from zero").
- Keeps photos of results in her phone/emails, writes dates & treatments from
  memory before visits, and delays booking with a new doctor.
- Over the past months, she has gone to the pharmacy and called out sick at work
  a few times. What started out as minor back pain has progressed in intensity,
  and she is noticing more symptoms like weight loss and loss of appetite. She
  also experiences several mild symptoms such as fatigue and a persistent cough,
  but ignores them as they usually resolve quickly although frequently.
- She has been talking to Mo all this time.
"""
from typing import Any


def _iso(day: str, hhmm: str = "09:00") -> str:
    return f"{day}T{hhmm}:00Z"


def _norm_lang(lang: str | None) -> str:
    return "fr" if str(lang or "").strip().lower().startswith("fr") else "en"


def default_specialists(lang: str = "en") -> list[dict[str, Any]]:
    """Alan-approved specialist directory (address & GDPR consent known upstream)."""
    is_fr = _norm_lang(lang) == "fr"
    return [
        {
            "id": "sp_picard",
            "name": "Dr. Lucas Picard",
            "specialty": "Oncologue" if is_fr else "Oncologist",
            "city": "Paris",
            "hospital": "Hôpital Saint-Louis" if is_fr else "Saint Louis Hospital",
            "alan_approved": True,
            "gdpr_consented": True,
        },
        {
            "id": "sp_martin_lyon",
            "name": "Dr. Claire Martin",
            "specialty": "Cardiologue" if is_fr else "Cardiologist",
            "city": "Lyon",
            "hospital": "Clinique du Parc",
            "alan_approved": True,
            "gdpr_consented": True,
        },
        {
            "id": "sp_martin_paris",
            "name": "Dr. Claire Martin",
            "specialty": "Dermatologue" if is_fr else "Dermatologist",
            "city": "Paris",
            "hospital": "Centre Médical Monceau",
            "alan_approved": True,
            "gdpr_consented": True,
        },
        {
            "id": "sp_bernard",
            "name": "Dr. Antoine Bernard",
            "specialty": "Médecin généraliste" if is_fr else "General Practitioner",
            "city": "Paris",
            "hospital": "Cabinet République",
            "alan_approved": True,
            "gdpr_consented": True,
        },
        {
            "id": "sp_moreau",
            "name": "Dr. Sophie Moreau",
            "specialty": "Pneumologue" if is_fr else "Pulmonologist",
            "city": "Paris",
            "hospital": "Hôpital Bichat",
            "alan_approved": True,
            "gdpr_consented": True,
        },
    ]


def default_appointments(mode: str = "one", lang: str = "en") -> list[dict[str, Any]]:
    """Stubbed upcoming Alan appointments for Camille (supports 1 / 2 / 0 demo modes)."""
    is_fr = _norm_lang(lang) == "fr"
    apt_1 = {
        "id": "apt_1",
        "specialist_id": "sp_picard",
        "date": "2027-01-13",
        "specialty": "Oncologue" if is_fr else "Oncologist",
        "location": "Hôpital Saint-Louis, Paris" if is_fr else "Saint Louis Hospital, Paris",
        "status": "scheduled",
    }
    apt_2 = {
        "id": "apt_2",
        "specialist_id": "sp_moreau",
        "date": "2027-01-22",
        "specialty": "Pneumologue" if is_fr else "Pulmonologist",
        "location": "Hôpital Bichat, Paris",
        "status": "scheduled",
    }
    if mode == "two":
        return [apt_1, apt_2]
    if mode == "none":
        return []
    return [apt_1]


def default_before_state() -> dict[str, Any]:
    """Initial Before-phase state machine & draft persistence (agent-before.md §4)."""
    return {
        "phase": "onboarding",
        "state": "CHOOSE_PHASE",
        "member_consent": False,
        "draft_text": "",
        "selected_appointment_id": None,
        "selected_specialist_id": None,
        "brief": None,
        "sent_briefs": [],
        "urgent_exit": None,
        "last_error": None,
        "next_brief_num": 1,
        "appointment_demo_mode": "one",
    }


def _build_camille_state_fr() -> dict[str, Any]:
    """Return Camille's pre-diagnosis longitudinal state in natural French (friendly 'tu' tone)."""
    sessions_meta = [
        ("14 juil.", "sess_1", "2026-07-14"),
        ("19 août", "sess_2", "2026-08-19"),
        ("22 sept.", "sess_3", "2026-09-22"),
        ("16 oct.", "sess_4", "2026-10-16"),
        ("8 nov.", "sess_5", "2026-11-08"),
        ("28 nov.", "sess_6", "2026-11-28"),
    ]

    state: dict[str, Any] = {
        "lang": "fr",
        "sessions": [
            {
                "id": sid,
                "number": i + 1,
                "date_label": label,
                "messages": [],
                "llm_history": [],
                "created_at": _iso(day),
            }
            for i, (label, sid, day) in enumerate(sessions_meta)
        ],
        "active_session_id": "sess_6",
        "next_memory_num": 1,
        "next_visit_num": 1,
        "memories": [],
        "visits": [],
        "skipped_memories": [],
        "episodes": [],
        "pending_confirmations": [],
        "commitments": [],
        "escalations": [],
        "traces": [],
        "totals": {"turns": 5, "input_tokens": 18420, "output_tokens": 3190},
        "specialists": default_specialists("fr"),
        "appointments": default_appointments("one", "fr"),
        "before": default_before_state(),
    }

    def mem(
        fact: str,
        category: str,
        salience: str,
        noted: str,
        sid: str,
        created_day: str,
        updated_day: str | None = None,
        *,
        temporary: bool = False,
        status: str = "active",
        history: list[dict[str, Any]] | None = None,
    ) -> str:
        mid = f"mem_{state['next_memory_num']}"
        state["next_memory_num"] += 1
        state["memories"].append({
            "id": mid,
            "fact": fact,
            "category": category,
            "salience": salience,
            "is_temporary": temporary,
            "status": status,
            "noted_date": noted,
            "source_session": sid,
            "created_at": _iso(created_day),
            "last_updated_at": _iso(updated_day or created_day),
            "history": history or [],
        })
        return mid

    # --- Profil, continuité des soins & préférences --------------------------
    m_profile = mem(
        "Camille, 34 ans · Cheffe de projet · Membre Alan",
        "profile", "medium", "14 juil.", "sess_1", "2026-07-14",
    )
    m_doctors = mem(
        "A changé de médecin deux fois en 3 ans ; voit plusieurs spécialistes",
        "profile", "high", "14 juil.", "sess_1", "2026-07-14",
    )
    m_pref = mem(
        "Repousse la prise de RDV ; n'aime pas répéter tout son dossier",
        "preference", "medium", "14 juil.", "sess_1", "2026-07-14",
    )

    # --- Douleur au dos évolutive, pharmacie & arrêts ------------------------
    m_back = mem(
        "Douleur au dos — légère en juillet, en augmentation progressive",
        "symptom_pattern", "high", "14 juil.", "sess_1", "2026-07-14", "2026-11-08",
        history=[
            {
                "date": "22 sept.",
                "from_status": "active",
                "to_status": "active",
                "prev_fact": "Légère douleur au dos apparue en juillet",
                "reason": "Intensité en hausse ; passage en pharmacie pour se soulager",
            },
            {
                "date": "8 nov.",
                "from_status": "active",
                "to_status": "active",
                "prev_fact": "Douleur au dos qui s'accentue depuis juillet",
                "reason": "Plus marquée à nouveau ; a contribué à un jour d'arrêt",
            },
        ],
    )
    m_pharmacy = mem(
        "Plusieurs passages en pharmacie : ibuprofène et sirop toux (août–nov.)",
        "medication", "medium", "19 août", "sess_2", "2026-08-19", "2026-11-08",
    )
    m_sick = mem(
        "Plusieurs jours d'absence au travail pour maladie (août–nov.)",
        "lifestyle", "medium", "19 août", "sess_2", "2026-08-19", "2026-11-08",
    )

    # --- Symptômes légers récurrents -----------------------------------------
    m_cough = mem(
        "Toux persistante — passe vite mais revient régulièrement",
        "symptom_pattern", "high", "19 août", "sess_2", "2026-08-19", "2026-10-16",
        history=[
            {
                "date": "16 oct.",
                "from_status": "active",
                "to_status": "active",
                "prev_fact": "Petite toux intermittente en août",
                "reason": "Revient fréquemment même si chaque épisode passe vite",
            },
        ],
    )
    m_throat_resolved = mem(
        "Légère irritation de la gorge après la clim du train (août 2026)",
        "acute_episode", "low", "19 août", "sess_2", "2026-08-19", "2026-09-22",
        temporary=True, status="resolved",
        history=[
            {
                "date": "22 sept.",
                "from_status": "active",
                "to_status": "resolved",
                "prev_fact": "Légère irritation de la gorge après la clim du train (août 2026)",
                "reason": "Passée en quelques jours ; distincte de la toux récurrente",
            },
        ],
    )
    m_fatigue = mem(
        "Fatigue récurrente — coups de pompe légers qui reviennent souvent",
        "symptom_pattern", "high", "22 sept.", "sess_3", "2026-09-22", "2026-11-08",
    )

    # --- Symptômes généraux plus récents -------------------------------------
    m_appetite = mem(
        "Baisse d'appétit marquée depuis quelques semaines",
        "symptom_pattern", "high", "16 oct.", "sess_4", "2026-10-16",
    )
    m_weight = mem(
        "Perte de poids involontaire (~4 kg) ces derniers mois",
        "symptom_pattern", "high", "8 nov.", "sess_5", "2026-11-08",
    )

    # --- Allergies, traitements & intolérances -------------------------------
    m_allergy = mem(
        "Allergie à la pénicilline (urticaire en 2023) — éviter l'amoxicilline",
        "medication", "high", "14 juil.", "sess_1", "2026-07-14",
    )
    m_iron_intol = mem(
        "Fer oral (Tardyferon) : nausées et douleurs d'estomac en 2025",
        "medication", "high", "14 juil.", "sess_1", "2026-07-14",
    )
    m_vitd = mem(
        "Prend de la vitamine D3 1000 UI par jour depuis mars 2025",
        "medication", "medium", "14 juil.", "sess_1", "2026-07-14",
    )

    # --- Bilans, imagerie & antécédents --------------------------------------
    m_labs = mem(
        "Bilan juin 2026 : ferritine basse (14 ng/mL), hémoglobine 11,4 g/dL",
        "condition_or_lab", "high", "14 juil.", "sess_1", "2026-07-14",
    )
    m_labs_2025 = mem(
        "Bilan mars 2025 : vitamine D basse (18 ng/mL), TSH normale (1,9)",
        "condition_or_lab", "medium", "14 juil.", "sess_1", "2026-07-14",
    )
    m_xray = mem(
        "Radio pulmonaire oct. 2024 (bronchite) : poumons clairs",
        "condition_or_lab", "medium", "14 juil.", "sess_1", "2026-07-14",
    )
    m_surgery = mem(
        "Appendicectomie en 2016 — cœlioscopie sans complication",
        "condition_or_lab", "medium", "14 juil.", "sess_1", "2026-07-14",
    )
    m_asthma = mem(
        "Asthme léger dans l'enfance — plus d'inhalateur depuis 22 ans",
        "condition_or_lab", "medium", "14 juil.", "sess_1", "2026-07-14",
    )
    m_family = mem(
        "Antécédents familiaux : mère hypothyroïdie ; père HTA à 60 ans",
        "profile", "medium", "14 juil.", "sess_1", "2026-07-14",
    )
    m_lifestyle = mem(
        "Non-fumeuse ; alcool occasionnel ; marche quotidienne",
        "lifestyle", "low", "14 juil.", "sess_1", "2026-07-14",
    )
    m_vaccines = mem(
        "Vaccins à jour : rappel tétanos 2022, vaccin grippe oct. 2025",
        "profile", "low", "14 juil.", "sess_1", "2026-07-14",
    )

    # --- Anciens épisodes résolus --------------------------------------------
    mem(
        "Bronchite aiguë (oct. 2024) — traitée par azithromycine, guérie",
        "acute_episode", "medium", "14 juil.", "sess_1", "2024-10-09", "2024-10-25",
        temporary=True, status="resolved",
        history=[
            {
                "date": "25 oct. 2024",
                "from_status": "active",
                "to_status": "resolved",
                "prev_fact": "Bronchite aiguë traitée 5 jours par azithromycine",
                "reason": "Symptômes totalement disparus après les antibiotiques",
            },
        ],
    )
    mem(
        "Entorse cheville droite en courant (mai 2023) — rétablie après kiné",
        "acute_episode", "low", "14 juil.", "sess_1", "2023-05-12", "2023-07-01",
        temporary=True, status="resolved",
    )

    # --- Consultations passées enregistrées (2024–2026) ----------------------
    state["visits"] = [
        {
            "id": "visit_3",
            "appointment_date": "2026-06-18",
            "date_display": "18 juin 2026",
            "doctor_name": "Dr. Antoine Bernard",
            "specialty": "Médecin généraliste",
            "title": "Bilan annuel & résultats sanguins",
            "summary": (
                "Consultation de routine avec le nouveau médecin traitant Dr. Bernard après ton installation à Paris. "
                "La prise de sang montre une ferritine basse (14 ng/mL) et une légère anémie (hémoglobine 11,4 g/dL) ; "
                "l'allergie à la pénicilline et l'intolérance digestive au Tardyferon ont été notées. "
                "Il a conseillé du bisglycinate de fer plus doux et un bilan de contrôle à l'automne."
            ),
            "key_findings": [
                "Ferritine à 14 ng/mL (basse)",
                "Hémoglobine à 11,4 g/dL (légèrement basse)",
                "Tension 116/72, pouls 68, examen clinique normal",
                "Allergie à la pénicilline et intolérance digestive au Tardyferon notées",
            ],
            "plan_and_medications": [
                "Poursuivre la vitamine D3 1000 UI par jour",
                "Envisager du bisglycinate de fer plus doux à la place du Tardyferon",
                "Refaire un contrôle ferritine et NFS dans 3 à 4 mois",
            ],
            "follow_ups": [
                "Recontrôler la ferritine et la numération sanguine à l'automne 2026",
            ],
            "transcript": (
                "Dr. Bernard : Bienvenue au cabinet, Camille. J'ai reçu ton bilan sanguin de juin : "
                "la ferritine est basse à 14 ng/mL et l'hémoglobine est à 11,4 g/dL.\n"
                "Camille : Ça explique pourquoi je me sentais un peu à plat. Pour info, je suis allergique à la pénicilline "
                "— j'ai fait de l'urticaire en 2023 — et les comprimés de fer classiques comme le Tardyferon m'avaient retourné l'estomac l'an dernier.\n"
                "Dr. Bernard : Très bien, je note les deux dans ton dossier. Continue la vitamine D 1000 UI par jour, "
                "essaie un bisglycinate de fer si tu le tolères, et on refera un bilan sanguin à l'automne."
            ),
            "saved_memory_ids": [m_labs, m_allergy, m_iron_intol],
            "updated_memory_ids": [],
            "skipped_count": 0,
            "pending_confirmation_ids": [],
            "scheduled_commitment_ids": [],
            "episodes_under_care": [],
            "unsourced_quantities": [],
            "session_id": "sess_1",
            "created_at": _iso("2026-06-18", "11:00"),
        },
        {
            "id": "visit_2",
            "appointment_date": "2025-03-12",
            "date_display": "12 mars 2025",
            "doctor_name": "Dr. Claire Martin",
            "specialty": "Dermatologue",
            "title": "Contrôle annuel des grains de beauté & bilan fatigue",
            "summary": (
                "Examen complet des grains de beauté parfaitement rassurant (nævus bénins uniquement). "
                "Comme tu mentionnais une fatigue hivernale et la peau sèche, un bilan vitamine D et thyroïde a été prescrit : "
                "carence en vitamine D (18 ng/mL) et TSH normale (1,9 mUI/L). "
                "Mise en place d'une supplémentation quotidienne en vitamine D3 1000 UI."
            ),
            "key_findings": [
                "Contrôle dermatologique complet : grains de beauté bénins, aucune lésion atypique",
                "Vitamine D à 18 ng/mL (carence)",
                "TSH à 1,9 mUI/L (bilan thyroïdien normal)",
            ],
            "plan_and_medications": [
                "Démarrer vitamine D3 (cholécalciférol) 1000 UI une fois par jour",
                "Contrôle dermatologique de routine dans 12 à 18 mois",
            ],
            "follow_ups": [
                "Contrôle annuel des grains de beauté",
            ],
            "transcript": (
                "Dr. Martin : Tous vos grains de beauté sont tout à fait bénins aujourd'hui. Sur le bilan fait pour la peau sèche "
                "et la fatigue d'hiver, la thyroïde est normale avec une TSH à 1,9, mais la vitamine D est basse à 18 ng/mL.\n"
                "Camille : Tant mieux — ma mère a une hypothyroïdie donc je m'inquiète toujours pour la thyroïde.\n"
                "Dr. Martin : La vôtre va très bien. Prenez de la vitamine D3 1000 UI par jour et revenez dans un an environ."
            ),
            "saved_memory_ids": [m_labs_2025, m_vitd, m_family],
            "updated_memory_ids": [],
            "skipped_count": 0,
            "pending_confirmation_ids": [],
            "scheduled_commitment_ids": [],
            "episodes_under_care": [],
            "unsourced_quantities": [],
            "session_id": "sess_1",
            "created_at": _iso("2025-03-12", "15:30"),
        },
        {
            "id": "visit_1",
            "appointment_date": "2024-10-09",
            "date_display": "9 oct. 2024",
            "doctor_name": "Dr. Marc Lefèvre",
            "specialty": "Médecin généraliste",
            "title": "Bronchite aiguë & lecture de radio pulmonaire",
            "summary": (
                "Vue par ton ancien généraliste Dr. Lefèvre pour 10 jours de toux et petite fièvre. "
                "La radio pulmonaire montrait des poumons clairs, sans foyer ni anomalie. "
                "Traitement de 5 jours par azithromycine (amoxicilline évitée suite à l'urticaire à la pénicilline en 2023) ; guérison complète."
            ),
            "key_findings": [
                "Radio pulmonaire (oct. 2024) : poumons clairs, aucune anomalie",
                "Bronchite aiguë",
                "Allergie à la pénicilline confirmée (urticaire en 2023)",
            ],
            "plan_and_medications": [
                "Azithromycine 500 mg le jour 1, puis 250 mg jours 2 à 5 (terminé)",
                "Repos et hydratation",
            ],
            "follow_ups": [
                "Reconsulter uniquement si la toux dure plus de 3 semaines (résolu)",
            ],
            "transcript": (
                "Dr. Lefèvre : Votre radio pulmonaire est complètement claire — pas de pneumonie, juste une bronchite aiguë. "
                "Comme vous avez fait de l'urticaire avec la pénicilline l'an dernier, on évite l'amoxicilline et on part sur 5 jours d'azithromycine.\n"
                "Camille : Parfait, merci. Et mon vieil asthme d'enfance ne s'est pas du tout réveillé.\n"
                "Dr. Lefèvre : Les poumons sont bien clairs à l'auscultation. Reposez-vous et revenez si la toux traîne au-delà de trois semaines."
            ),
            "saved_memory_ids": [m_xray, m_asthma],
            "updated_memory_ids": [],
            "skipped_count": 0,
            "pending_confirmation_ids": [],
            "scheduled_commitment_ids": [],
            "episodes_under_care": [],
            "unsourced_quantities": [],
            "session_id": "sess_1",
            "created_at": _iso("2024-10-09", "10:15"),
        },
    ]
    state["next_visit_num"] = 4

    # --- Échanges passés (sess_6 reste vide pour démarrer la démo) -----------
    past_exchanges = [
        (
            0, "2026-07-14",
            "Salut Mo — moi c'est Camille, 34 ans, cheffe de projet assurée chez Alan. J'ai changé de médecin deux fois en trois ans et je vois plusieurs spécialistes, donc j'en ai marre de repartir de zéro à chaque fois. J'ai aussi une petite douleur au dos qui a commencé cette semaine, et c'est la course au travail.",
            "Enchanté Camille. Je vais garder le fil de ton historique dans le temps pour que tu n'aies plus à tout reconstituer de mémoire. J'ai bien noté ta légère douleur au dos apparue en juillet — tiens-moi au courant de son évolution dans les prochaines semaines.",
            [m_profile, m_doctors, m_pref, m_back], [], 1,
        ),
        (
            1, "2026-08-19",
            "J'ai dû poser un jour d'arrêt hier et passer à la pharmacie. Mon dos me fait encore mal, j'ai une petite toux qui va et qui vient, et la gorge un peu irritée après un trajet en train glacé.",
            "Désolé que tu aies dû t'arrêter. J'ai noté le passage en pharmacie, le jour d'arrêt et cette petite toux en plus de ton mal de dos. J'espère que l'irritation de la gorge due au train va vite passer.",
            [m_pharmacy, m_sick, m_cough, m_throat_resolved], [], 0,
        ),
        (
            2, "2026-09-22",
            "La gorge irritée du mois d'août est vite passée. Par contre mon mal de dos est nettement plus fort qu'en juillet — je suis repassée à la pharmacie. J'ai aussi des coups de fatigue, même si ça passe assez vite. Peut-être qu'il faut juste que je change de matelas ?",
            "Bonne nouvelle pour ta gorge — je marque ça comme résolu. J'ai mis à jour ta douleur au dos puisqu'elle s'est accentuée depuis juillet, et j'ai noté cette fatigue récurrente pour garder une trace de sa fréquence.",
            [m_fatigue], [m_back, m_throat_resolved], 1,
        ),
        (
            3, "2026-10-16",
            "Encore un jour d'arrêt cette semaine et j'ai annulé un dîner avec des amis. Cette petite toux revient tout le temps même si elle passe vite à chaque fois, donc je n'y fais pas trop attention. Et depuis peu, j'ai remarqué que j'ai vraiment moins d'appétit.",
            "Je garde tout ça ensemble dans ton fil : la toux qui revient souvent, la baisse d'appétit et ce nouvel arrêt. Tu n'as pas à deviner seule ce qui compte — on a toute la chronologie prête dès que tu voudras voir un médecin.",
            [m_appetite], [m_cough, m_sick], 1,
        ),
        (
            4, "2026-11-08",
            "Mon mal de dos a encore augmenté — nouveau passage à la pharmacie et encore une journée d'arrêt. La fatigue revient toujours, et franchement j'ai remarqué que je perds du poids aussi avec cette baisse d'appétit. Je repousse sans arrêt la prise de rendez-vous parce que je redoute de tout réexpliquer depuis le début.",
            "Merci de m'en parler, Camille. En mettant les derniers mois côte à côte, ta douleur au dos a progressé régulièrement, et il y a maintenant une perte de poids involontaire et une baisse d'appétit, en plus de la fatigue récurrente, de la toux persistante et de plusieurs arrêts. Quand tu seras prête, je peux tout rassembler dans une synthèse claire pour que tu n'aies pas à repartir de zéro avec un médecin.",
            [m_weight], [m_back, m_pharmacy, m_sick, m_fatigue], 0,
        ),
    ]

    for idx, day, user_txt, mo_txt, saved_ids, updated_ids, skipped_cnt in past_exchanges:
        sess = state["sessions"][idx]
        sess["messages"] = [
            {
                "id": f"msg_{idx + 1}u",
                "role": "user",
                "text": user_txt,
                "created_at": _iso(day, "09:05"),
            },
            {
                "id": f"msg_{idx + 1}a",
                "role": "assistant",
                "text": mo_txt,
                "model": "gemini-3.1-flash-lite",
                "saved_ids": saved_ids,
                "updated_ids": updated_ids,
                "skipped_count": skipped_cnt,
                "escalation_ids": [],
                "created_at": _iso(day, "09:06"),
            },
        ]
        sess["llm_history"] = [
            {"role": "user", "content": user_txt},
            {"role": "assistant", "content": mo_txt},
        ]

    # --- Épisodes ouverts suivis par les règles de slots ---------------------
    state["episodes"] = [
        {
            "id": "ep_back_pain",
            "label": "douleur au dos",
            "status": "open",
            "slots": {
                "onset": {
                    "member_said": "une petite douleur au dos apparue en juillet qui a progressé en intensité",
                    "session_date": "14 juil.",
                    "recorded_at": _iso("2026-07-14"),
                },
                "time_course": {
                    "member_said": "revient régulièrement et a nettement augmenté ces derniers mois",
                    "session_date": "8 nov.",
                    "recorded_at": _iso("2026-11-08"),
                },
            },
            "opened_session": "14 juil.",
            "created_at": _iso("2026-07-14"),
            "updated_at": _iso("2026-11-08"),
        },
        {
            "id": "ep_cough",
            "label": "toux persistante",
            "status": "open",
            "slots": {
                "onset": {
                    "member_said": "petite toux qui va et qui vient depuis août",
                    "session_date": "19 août",
                    "recorded_at": _iso("2026-08-19"),
                },
                "time_course": {
                    "member_said": "passe vite donc je n'y fais pas trop attention, mais elle revient souvent",
                    "session_date": "16 oct.",
                    "recorded_at": _iso("2026-10-16"),
                },
            },
            "opened_session": "19 août",
            "created_at": _iso("2026-08-19"),
            "updated_at": _iso("2026-10-16"),
        },
    ]

    # --- Détails explicitement ignorés (non cliniques) -----------------------
    state["skipped_memories"] = [
        {
            "id": "sk_3",
            "snippet": "Dîner annulé avec des amis",
            "reason": "Vie sociale personnelle",
            "session_date": "16 oct.",
            "source_session": "sess_4",
            "created_at": _iso("2026-10-16"),
        },
        {
            "id": "sk_2",
            "snippet": "S'est demandé si le mal de dos venait du matelas",
            "reason": "Hypothèse informelle, non clinique",
            "session_date": "22 sept.",
            "source_session": "sess_3",
            "created_at": _iso("2026-09-22"),
        },
        {
            "id": "sk_1",
            "snippet": "Stress lié aux échéances au travail",
            "reason": "Discussion quotidienne professionnelle",
            "session_date": "14 juil.",
            "source_session": "sess_1",
            "created_at": _iso("2026-07-14"),
        },
    ]

    return state


def build_camille_state(lang: str = "en") -> dict[str, Any]:
    """Return a fresh copy of Camille's pre-diagnosis longitudinal state in 'en' or 'fr'."""
    if _norm_lang(lang) == "fr":
        return _build_camille_state_fr()

    sessions_meta = [
        ("Jul 14", "sess_1", "2026-07-14"),
        ("Aug 19", "sess_2", "2026-08-19"),
        ("Sep 22", "sess_3", "2026-09-22"),
        ("Oct 16", "sess_4", "2026-10-16"),
        ("Nov 08", "sess_5", "2026-11-08"),
        ("Nov 28", "sess_6", "2026-11-28"),
    ]

    state: dict[str, Any] = {
        "lang": "en",
        "sessions": [
            {
                "id": sid,
                "number": i + 1,
                "date_label": label,
                "messages": [],
                "llm_history": [],
                "created_at": _iso(day),
            }
            for i, (label, sid, day) in enumerate(sessions_meta)
        ],
        "active_session_id": "sess_6",
        "next_memory_num": 1,
        "next_visit_num": 1,
        "memories": [],
        "visits": [],
        "skipped_memories": [],
        "episodes": [],
        "pending_confirmations": [],
        "commitments": [],
        "escalations": [],
        "traces": [],
        "totals": {"turns": 5, "input_tokens": 18420, "output_tokens": 3190},
        "specialists": default_specialists("en"),
        "appointments": default_appointments("one", "en"),
        "before": default_before_state(),
    }

    def mem(
        fact: str,
        category: str,
        salience: str,
        noted: str,
        sid: str,
        created_day: str,
        updated_day: str | None = None,
        *,
        temporary: bool = False,
        status: str = "active",
        history: list[dict[str, Any]] | None = None,
    ) -> str:
        mid = f"mem_{state['next_memory_num']}"
        state["next_memory_num"] += 1
        state["memories"].append({
            "id": mid,
            "fact": fact,
            "category": category,
            "salience": salience,
            "is_temporary": temporary,
            "status": status,
            "noted_date": noted,
            "source_session": sid,
            "created_at": _iso(created_day),
            "last_updated_at": _iso(updated_day or created_day),
            "history": history or [],
        })
        return mid

    # --- Profile, care continuity & preferences ------------------------------
    m_profile = mem(
        "Camille, 34 · Project manager · Alan member",
        "profile", "medium", "Jul 14", "sess_1", "2026-07-14",
    )
    m_doctors = mem(
        "Switched doctors twice in 3 years; sees multiple specialists",
        "profile", "high", "Jul 14", "sess_1", "2026-07-14",
    )
    m_pref = mem(
        "Delays new doctors; hates repeating her full medical story",
        "preference", "medium", "Jul 14", "sess_1", "2026-07-14",
    )

    # --- Progressing back pain, pharmacy visits & sick days ------------------
    m_back = mem(
        "Back pain — started mild in July, steadily getting worse",
        "symptom_pattern", "high", "Jul 14", "sess_1", "2026-07-14", "2026-11-08",
        history=[
            {
                "date": "Sep 22",
                "from_status": "active",
                "to_status": "active",
                "prev_fact": "Minor back pain starting in July",
                "reason": "Progressed in intensity; visited pharmacy for relief",
            },
            {
                "date": "Nov 08",
                "from_status": "active",
                "to_status": "active",
                "prev_fact": "Worsening back pain since July",
                "reason": "More intense again; contributed to calling out sick",
            },
        ],
    )
    m_pharmacy = mem(
        "Several pharmacy trips for ibuprofen & cough syrup (Aug–Nov)",
        "medication", "medium", "Aug 19", "sess_2", "2026-08-19", "2026-11-08",
    )
    m_sick = mem(
        "Called out sick from work several times (Aug–Nov)",
        "lifestyle", "medium", "Aug 19", "sess_2", "2026-08-19", "2026-11-08",
    )

    # --- Mild recurring symptoms she tends to brush off ----------------------
    m_cough = mem(
        "Persistent cough — resolves quickly, keeps returning",
        "symptom_pattern", "high", "Aug 19", "sess_2", "2026-08-19", "2026-10-16",
        history=[
            {
                "date": "Oct 16",
                "from_status": "active",
                "to_status": "active",
                "prev_fact": "Mild cough on and off in August",
                "reason": "Keeps coming back frequently despite settling quickly",
            },
        ],
    )
    m_throat_resolved = mem(
        "Brief throat irritation after train AC in August 2026",
        "acute_episode", "low", "Aug 19", "sess_2", "2026-08-19", "2026-09-22",
        temporary=True, status="resolved",
        history=[
            {
                "date": "Sep 22",
                "from_status": "active",
                "to_status": "resolved",
                "prev_fact": "Brief throat irritation after train AC in August 2026",
                "reason": "Cleared within days; separate from recurring cough",
            },
        ],
    )
    m_fatigue = mem(
        "Recurring fatigue — mild spells that keep coming back",
        "symptom_pattern", "high", "Sep 22", "sess_3", "2026-09-22", "2026-11-08",
    )

    # --- Newer constitutional symptoms ---------------------------------------
    m_appetite = mem(
        "Noticeable loss of appetite over recent weeks",
        "symptom_pattern", "high", "Oct 16", "sess_4", "2026-10-16",
    )
    m_weight = mem(
        "Unintentional weight loss (~4 kg) over recent months",
        "symptom_pattern", "high", "Nov 08", "sess_5", "2026-11-08",
    )

    # --- Allergies, medications & intolerances -------------------------------
    m_allergy = mem(
        "Allergic to penicillin (hives in 2023) — avoid amoxicillin",
        "medication", "high", "Jul 14", "sess_1", "2026-07-14",
    )
    m_iron_intol = mem(
        "Oral iron (Tardyferon) caused nausea & stomach pain in 2025",
        "medication", "high", "Jul 14", "sess_1", "2026-07-14",
    )
    m_vitd = mem(
        "Takes vitamin D3 1000 IU daily since March 2025",
        "medication", "medium", "Jul 14", "sess_1", "2026-07-14",
    )

    # --- Past labs, imaging & medical / surgical / family history ------------
    m_labs = mem(
        "June 2026 labs: low ferritin (14 ng/mL), hemoglobin 11.4 g/dL",
        "condition_or_lab", "high", "Jul 14", "sess_1", "2026-07-14",
    )
    m_labs_2025 = mem(
        "March 2025 labs: low vitamin D (18 ng/mL), normal TSH (1.9)",
        "condition_or_lab", "medium", "Jul 14", "sess_1", "2026-07-14",
    )
    m_xray = mem(
        "Oct 2024 chest X-ray (for bronchitis): clear lungs",
        "condition_or_lab", "medium", "Jul 14", "sess_1", "2026-07-14",
    )
    m_surgery = mem(
        "Appendectomy in 2016 — uncomplicated laparoscopic surgery",
        "condition_or_lab", "medium", "Jul 14", "sess_1", "2026-07-14",
    )
    m_asthma = mem(
        "Mild childhood asthma — no inhaler needed since age 22",
        "condition_or_lab", "medium", "Jul 14", "sess_1", "2026-07-14",
    )
    m_family = mem(
        "Family history: mother hypothyroidism; father hypertension at 60",
        "profile", "medium", "Jul 14", "sess_1", "2026-07-14",
    )
    m_lifestyle = mem(
        "Non-smoker; occasional social alcohol; walks daily",
        "lifestyle", "low", "Jul 14", "sess_1", "2026-07-14",
    )
    m_vaccines = mem(
        "Vaccines up to date: tetanus booster 2022, flu shot Oct 2025",
        "profile", "low", "Jul 14", "sess_1", "2026-07-14",
    )

    # --- Older resolved past episodes ----------------------------------------
    mem(
        "Acute bronchitis (Oct 2024) — treated with azithromycin, cleared",
        "acute_episode", "medium", "Jul 14", "sess_1", "2024-10-09", "2024-10-25",
        temporary=True, status="resolved",
        history=[
            {
                "date": "Oct 25, 2024",
                "from_status": "active",
                "to_status": "resolved",
                "prev_fact": "Acute bronchitis treated with 5-day azithromycin",
                "reason": "Symptoms cleared completely after antibiotics",
            },
        ],
    )
    mem(
        "Right ankle sprain jogging (May 2023) — recovered after physio",
        "acute_episode", "low", "Jul 14", "sess_1", "2023-05-12", "2023-07-01",
        temporary=True, status="resolved",
    )

    # --- Recorded Past Doctor Visits (2024–2026 across different doctors) ----
    state["visits"] = [
        {
            "id": "visit_3",
            "appointment_date": "2026-06-18",
            "date_display": "Jun 18, 2026",
            "doctor_name": "Dr. Antoine Bernard",
            "specialty": "General Practitioner",
            "title": "Annual check-up & blood panel review",
            "summary": (
                "Routine check-up with new GP Dr. Bernard after relocating to Paris. "
                "Blood panel showed low ferritin (14 ng/mL) and mild anemia (hemoglobin 11.4 g/dL); "
                "documented penicillin allergy and prior intolerance to standard iron tablets (Tardyferon). "
                "Advised gentle iron bisglycinate and repeat labs in the autumn."
            ),
            "key_findings": [
                "Ferritin 14 ng/mL (low)",
                "Hemoglobin 11.4 g/dL (mildly low)",
                "Blood pressure 116/72, heart rate 68, normal exam",
                "Penicillin allergy and Tardyferon GI intolerance noted",
            ],
            "plan_and_medications": [
                "Continue vitamin D3 1000 IU daily",
                "Consider gentle iron bisglycinate instead of Tardyferon",
                "Repeat ferritin and CBC panel in 3–4 months",
            ],
            "follow_ups": [
                "Recheck ferritin and blood count in autumn 2026",
            ],
            "transcript": (
                "Dr. Bernard: Welcome to the practice, Camille. I see your June blood panel came back — "
                "ferritin is low at 14 ng/mL and hemoglobin is 11.4 g/dL.\n"
                "Camille: That makes sense, I've felt a bit run down. Just a heads-up, I'm allergic to penicillin "
                "— I broke out in hives in 2023 — and standard iron pills like Tardyferon wrecked my stomach last year.\n"
                "Dr. Bernard: Good to know, I've flagged both. Keep taking your vitamin D 1000 IU daily, try a gentler "
                "iron bisglycinate if tolerated, and let's repeat the blood panel in the autumn."
            ),
            "saved_memory_ids": [m_labs, m_allergy, m_iron_intol],
            "updated_memory_ids": [],
            "skipped_count": 0,
            "pending_confirmation_ids": [],
            "scheduled_commitment_ids": [],
            "episodes_under_care": [],
            "unsourced_quantities": [],
            "session_id": "sess_1",
            "created_at": _iso("2026-06-18", "11:00"),
        },
        {
            "id": "visit_2",
            "appointment_date": "2025-03-12",
            "date_display": "Mar 12, 2025",
            "doctor_name": "Dr. Claire Martin",
            "specialty": "Dermatologist",
            "title": "Annual skin check & baseline fatigue labs",
            "summary": (
                "Full-body mole check was completely normal with benign nevi only. "
                "Because Camille mentioned winter fatigue and dry skin, baseline vitamin D and thyroid labs "
                "were checked: vitamin D was deficient (18 ng/mL) while TSH was normal (1.9 mIU/L). "
                "Started daily vitamin D3 1000 IU."
            ),
            "key_findings": [
                "Full-body skin check: benign nevi, no atypical lesions",
                "Vitamin D 18 ng/mL (deficient)",
                "TSH 1.9 mIU/L (normal thyroid function)",
            ],
            "plan_and_medications": [
                "Start vitamin D3 (cholecalciferol) 1000 IU once daily",
                "Routine dermatology check in 12–18 months",
            ],
            "follow_ups": [
                "Annual mole check",
            ],
            "transcript": (
                "Dr. Martin: All your moles look completely benign today. On the labs we ran for your dry skin "
                "and winter tiredness, your thyroid is normal with a TSH of 1.9, but vitamin D is low at 18 ng/mL.\n"
                "Camille: Good to know — my mom has hypothyroidism so I always worry about thyroid.\n"
                "Dr. Martin: Yours looks fine. Start vitamin D3 1000 IU daily and come back in about a year."
            ),
            "saved_memory_ids": [m_labs_2025, m_vitd, m_family],
            "updated_memory_ids": [],
            "skipped_count": 0,
            "pending_confirmation_ids": [],
            "scheduled_commitment_ids": [],
            "episodes_under_care": [],
            "unsourced_quantities": [],
            "session_id": "sess_1",
            "created_at": _iso("2025-03-12", "15:30"),
        },
        {
            "id": "visit_1",
            "appointment_date": "2024-10-09",
            "date_display": "Oct 09, 2024",
            "doctor_name": "Dr. Marc Lefèvre",
            "specialty": "General Practitioner",
            "title": "Acute bronchitis & chest X-ray review",
            "summary": (
                "Seen by previous GP Dr. Lefèvre for 10 days of cough and low-grade fever. "
                "Chest X-ray showed clear lungs with no infiltrate or mass. Prescribed a 5-day course "
                "of azithromycin (avoiding amoxicillin due to 2023 penicillin hives); symptoms resolved fully."
            ),
            "key_findings": [
                "Chest X-ray (Oct 2024): clear lungs, no abnormalities",
                "Acute bronchitis",
                "Penicillin allergy confirmed (2023 hives)",
            ],
            "plan_and_medications": [
                "Azithromycin 500 mg day 1, then 250 mg days 2–5 (completed)",
                "Rest and hydration",
            ],
            "follow_ups": [
                "Return only if cough persists past 3 weeks (resolved)",
            ],
            "transcript": (
                "Dr. Lefèvre: Your chest X-ray came back completely clear — no pneumonia, just acute bronchitis. "
                "Since you had hives with penicillin last year, we'll skip amoxicillin and use a 5-day course of azithromycin.\n"
                "Camille: Great, thank you. And my old childhood asthma hasn't flared up at all.\n"
                "Dr. Lefèvre: Lungs sound clear now. Rest up and come back if the cough lingers past three weeks."
            ),
            "saved_memory_ids": [m_xray, m_asthma],
            "updated_memory_ids": [],
            "skipped_count": 0,
            "pending_confirmation_ids": [],
            "scheduled_commitment_ids": [],
            "episodes_under_care": [],
            "unsourced_quantities": [],
            "session_id": "sess_1",
            "created_at": _iso("2024-10-09", "10:15"),
        },
    ]
    state["next_visit_num"] = 4

    # --- Brief past session logs (sess_6 stays empty for a fresh demo start) -
    past_exchanges = [
        (
            0, "2026-07-14",
            "Hey Mo — I'm Camille, 34, project manager with Alan. I've switched doctors twice in the last three years and see a few specialists, so I'm exhausted from starting from zero every time. Also started getting some minor back pain this week, plus work deadlines have been chaos.",
            "Nice to meet you, Camille. I'll keep track of things over time so you don't have to piece dates together from scratch. I've noted your minor back pain starting in July — let me know how it behaves over the next couple of weeks.",
            [m_profile, m_doctors, m_pref, m_back], [], 1,
        ),
        (
            1, "2026-08-19",
            "Had to call out sick from work yesterday and stopped by the pharmacy. My back was acting up again, I've had this mild cough on and off, and my throat felt scratchy after a freezing train ride.",
            "Sorry you had to miss work. I've logged the pharmacy trip, the sick day, and that mild cough alongside your back pain. Hopefully the scratchy throat from the train settles quickly.",
            [m_pharmacy, m_sick, m_cough, m_throat_resolved], [], 0,
        ),
        (
            2, "2026-09-22",
            "That scratchy throat from August cleared up right away. My back pain is definitely more intense than it was in July though — went back to the pharmacy for it. I've also been getting waves of fatigue, though they usually pass pretty quickly. Maybe I just need a new mattress?",
            "Glad the throat cleared up — I'll mark that resolved. I updated your back pain since it's progressed since July, and noted the recurring fatigue too so we don't lose track of how often it comes back.",
            [m_fatigue], [m_back, m_throat_resolved], 1,
        ),
        (
            3, "2026-10-16",
            "Called out sick again this week and canceled dinner with friends. That mild cough keeps coming back even though it clears up fast each time, so I mostly ignore it. Lately I've also noticed I just don't have much of an appetite.",
            "I'm keeping track of all of these together for you: the cough returning frequently, the loss of appetite, and another sick day. You don't have to guess which ones matter on your own — we have the full timeline here whenever you're ready to see a doctor.",
            [m_appetite], [m_cough, m_sick], 1,
        ),
        (
            4, "2026-11-08",
            "My back pain has gotten noticeably worse again — another pharmacy run and another day off work. The fatigue is still popping up, and honestly I've noticed I'm losing weight too with this loss of appetite. I keep putting off booking with a new doctor because I dread explaining everything from scratch.",
            "Thank you for telling me, Camille. Putting the last few months side by side, your back pain has steadily progressed, and now there's unintentional weight loss and loss of appetite alongside the recurring fatigue, persistent cough, and multiple sick days. Whenever you're ready, I can pull everything into a clear brief so you don't have to start from zero with a doctor.",
            [m_weight], [m_back, m_pharmacy, m_sick, m_fatigue], 0,
        ),
    ]

    for idx, day, user_txt, mo_txt, saved_ids, updated_ids, skipped_cnt in past_exchanges:
        sess = state["sessions"][idx]
        sess["messages"] = [
            {
                "id": f"msg_{idx + 1}u",
                "role": "user",
                "text": user_txt,
                "created_at": _iso(day, "09:05"),
            },
            {
                "id": f"msg_{idx + 1}a",
                "role": "assistant",
                "text": mo_txt,
                "model": "gemini-3.1-flash-lite",
                "saved_ids": saved_ids,
                "updated_ids": updated_ids,
                "skipped_count": skipped_cnt,
                "escalation_ids": [],
                "created_at": _iso(day, "09:06"),
            },
        ]
        sess["llm_history"] = [
            {"role": "user", "content": user_txt},
            {"role": "assistant", "content": mo_txt},
        ]

    # --- Open episodes tracked by deterministic slot rules -------------------
    state["episodes"] = [
        {
            "id": "ep_back_pain",
            "label": "back pain",
            "status": "open",
            "slots": {
                "onset": {
                    "member_said": "started out as minor back pain in July and has progressed in intensity",
                    "session_date": "Jul 14",
                    "recorded_at": _iso("2026-07-14"),
                },
                "time_course": {
                    "member_said": "kept coming back and has gotten noticeably worse over the past months",
                    "session_date": "Nov 08",
                    "recorded_at": _iso("2026-11-08"),
                },
            },
            "opened_session": "Jul 14",
            "created_at": _iso("2026-07-14"),
            "updated_at": _iso("2026-11-08"),
        },
        {
            "id": "ep_cough",
            "label": "persistent cough",
            "status": "open",
            "slots": {
                "onset": {
                    "member_said": "mild cough on and off since August",
                    "session_date": "Aug 19",
                    "recorded_at": _iso("2026-08-19"),
                },
                "time_course": {
                    "member_said": "usually resolves quickly so I ignore it, although it comes back frequently",
                    "session_date": "Oct 16",
                    "recorded_at": _iso("2026-10-16"),
                },
            },
            "opened_session": "Aug 19",
            "created_at": _iso("2026-08-19"),
            "updated_at": _iso("2026-10-16"),
        },
    ]

    # --- Explicitly skipped non-clinical noise -------------------------------
    state["skipped_memories"] = [
        {
            "id": "sk_3",
            "snippet": "Canceled dinner plans with friends",
            "reason": "Personal social plans",
            "session_date": "Oct 16",
            "source_session": "sess_4",
            "created_at": _iso("2026-10-16"),
        },
        {
            "id": "sk_2",
            "snippet": "Wondered if back pain is from her mattress",
            "reason": "Casual speculation, not clinical",
            "session_date": "Sep 22",
            "source_session": "sess_3",
            "created_at": _iso("2026-09-22"),
        },
        {
            "id": "sk_1",
            "snippet": "Vented about work deadlines",
            "reason": "Day-to-day work chatter",
            "session_date": "Jul 14",
            "source_session": "sess_1",
            "created_at": _iso("2026-07-14"),
        },
    ]

    return state


if __name__ == "__main__":
    import agent

    seeded = build_camille_state()
    agent.save_state(seeded)
    active_count = sum(1 for m in seeded["memories"] if m["status"] == "active")
    resolved_count = sum(1 for m in seeded["memories"] if m["status"] != "active")
    print(f"Seeded {agent.STATE_FILE}")
    print(
        f"  {active_count} active memories ({resolved_count} resolved), "
        f"{len(seeded['sessions'])} sessions (active: {seeded['active_session_id']}), "
        f"{len(seeded['episodes'])} open episodes, "
        f"{len(seeded['skipped_memories'])} skipped items"
    )
