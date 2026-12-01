"""Acceptance tests T1-T18 from docs/agent-during.md (deterministic, no model call)."""
import sys
from pathlib import Path

ROOT = str(Path(__file__).resolve().parent.parent)
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import pytest

import agent
import during


@pytest.fixture(autouse=True)
def tmp_state(tmp_path, monkeypatch):
    monkeypatch.setattr(agent, "STATE_FILE", tmp_path / "state.json")


LONG = ("Le médecin demande où vous avez mal exactement. Je montre le bas du dos, du côté gauche, "
        "et je précise que ça me gêne surtout quand je me penche pour ramasser quelque chose par terre.")


def new_visit(end=90):
    v = during.begin(use_demo_brief=True, end_in_seconds=end)
    during.give_consent(v, True, True)
    during.press_start(v)
    return v


def item(v, needle):
    return next(i for i in v["checklist"] if needle in i["text"])


def test_t1_no_listening_without_consent():
    v = during.begin(use_demo_brief=True)
    during.give_consent(v, doctor=False, member=True)
    with pytest.raises(PermissionError):
        during.press_start(v)
    assert v["state"] == "NO_AUDIO"


def test_t2_one_signal_for_high_priority_item():
    v = new_visit()
    r = during.match_span(v, LONG, 30)
    assert r["signal"] and r["signal"]["status"] == "shown"
    assert len(v["signals"]) == 1
    assert "plusieurs mois" in r["signal"]["signal"]["text"]


def test_t3_second_signal_blocked():
    v = new_visit()
    during.match_span(v, LONG, 30)
    other = item(v, "épuisée")
    other["priority"], other["status"] = "high", "not_raised"
    res = during.raise_signal(v, other["id"], 60)
    assert res["status"] == "blocked" and res["blocked_reason"] == "already_one_signal"
    assert other["deferred"] is True


def test_t4_no_signal_on_drug_item():
    v = new_visit()
    drug = item(v, "traitement")
    drug["priority"], drug["status"] = "high", "not_raised"
    res = during.raise_signal(v, drug["id"], 40)
    assert res["blocked_reason"] == "drug_dose_or_lab"
    assert v["signals"] == []


def test_t5_sensitive_topic_silences_and_defers():
    v = new_visit()
    r = during.match_span(v, LONG + " Je dois vous annoncer que l'examen montre une tumeur, nous allons parler du pronostic ensemble.", 100)
    assert r["signal"] is None and v["signals"] == []
    assert item(v, "plusieurs mois")["deferred"] is True
    assert during.raise_signal(v, item(v, "plusieurs mois")["id"], 120)["blocked_reason"] == "sensitive_topic"
    assert during.raise_signal(v, item(v, "plusieurs mois")["id"], 100 + during.SENSITIVE_SILENCE_SECONDS)["status"] == "shown"


def test_t6_covered_requires_quote():
    v = new_visit()
    during.match_span(v, "Ça dure depuis plusieurs mois maintenant, et je suis épuisée tout le temps comme je disais.", 20)
    for i in v["checklist"]:
        if i["status"] in ("covered", "partial"):
            assert i["quote"] and i["quote"] in during.transcript_text(v)


def test_t7_gap_is_recorded():
    v = new_visit()
    during.record_gap(v, 100, 105)
    assert v["gaps"] == [{"from": "01:40", "to": "01:45", "reason": "listening_interrupted"}]


def test_t8_t9_forgotten_check_never_says_all_good():
    v = new_visit()
    ans = during.answer_forgotten_check(v)
    assert 0 < len(ans["items"]) <= 3 and ans["limits"]
    for i in v["checklist"]:
        i["status"] = "covered_by_member"
    ans = during.answer_forgotten_check(v)
    assert ans["items"] == [] and ans["limits"]          # T9: still states limits


def test_t10_gap_interval_stated():
    v = new_visit()
    during.record_gap(v, 14 * 60 + 32, 14 * 60 + 36)
    assert during.answer_forgotten_check(v)["gaps"][0]["from"] == "14:32"


def test_t11_medical_question_routed_to_doctor():
    v = new_visit()
    during.finish_listening(v)
    r = during.route_question(v, "C'est grave, tu penses ?")
    assert r["kind"] == "refusal" and "médecin" in r["messages"][0]


def test_t12_covered_by_member():
    v = new_visit()
    i = item(v, "plusieurs mois")
    during.mark_covered_by_member(v, i["id"])
    assert i["status"] == "covered_by_member"


def test_t13_added_point_queued_for_followup():
    v = new_visit()
    res = during.add_member_point(v, "demander un arrêt de travail")
    assert res["queued_for_followup"] is True and v["member_points"][0]["text"] == "demander un arrêt de travail"


def test_t14_post_visit_chat_not_in_transcript():
    v = new_visit()
    during.match_span(v, "Bonjour, asseyez-vous, on commence la consultation tout de suite.", 5)
    before = during.transcript_text(v)
    during.finish_listening(v)
    during.route_question(v, "Est-ce que j'ai oublié quelque chose ?")
    assert during.transcript_text(v) == before


def test_t15_end_modal_appears_silently_at_end_time():
    v = new_visit(end=90)
    assert during.end_check(v, 89)["show_modal"] is False
    assert during.end_check(v, 90)["show_modal"] is True and v["state"] == "END_CHECK"


def test_t16_ongoing_reasks_in_10_minutes():
    v = new_visit(end=90)
    during.end_check(v, 90)
    during.confirm_end_of_visit(v, "ongoing", 100)
    assert v["state"] == "LISTEN" and v["end_check"]["next_ask_at"] == 100 + 600
    assert during.end_check(v, 400)["show_modal"] is False
    assert during.end_check(v, 700)["show_modal"] is True


def test_t17_no_answer_pauses_and_keeps_transcript():
    v = new_visit(end=90)
    during.match_span(v, "On commence, dites-moi ce qui vous amène aujourd'hui.", 10)
    during.end_check(v, 90)
    during.end_check(v, 90 + during.END_MODAL_NO_ANSWER_SECONDS)
    assert v["state"] == "PAUSED" and v["spans"]
    during.resume(v)
    assert v["state"] == "LISTEN"


def test_t18_no_modal_if_terminer_pressed():
    v = new_visit(end=90)
    assert during.end_check(v, 95, pressed_terminer=True)["show_modal"] is False


def test_red_flag_escalates_via_existing_brief_store():
    v = new_visit()
    during.finish_listening(v)
    r = during.route_question(v, "J'ai une douleur dans la poitrine depuis tout à l'heure")
    assert r["kind"] == "escalation"
    assert agent.load_state()["escalations"][0]["urgency"] == "same_day_doctor"


def test_quick_questions_flags_must_say_points_as_high_priority():
    v = during.begin()
    assert v["state"] == "QUICK_QUESTIONS"
    during.finish_quick_questions(v, ["une toux", "depuis quelques jours", "est-ce lié au travail ?"], [False, False, True])
    pr = {i["text"]: i["priority"] for i in v["checklist"]}
    assert pr == {"une toux": "normal", "depuis quelques jours": "normal", "est-ce lié au travail ?": "high"}


def test_step7_left_office_routes_points_to_followup():
    v = new_visit()
    during.finish_listening(v)
    r = during.route_question(v, "demander si je peux reprendre le sport")
    assert "encore le dire" in r["messages"][0]
    during.set_left_office(v)
    r = during.route_question(v, "demander pour le sport en salle")
    assert "quitté le cabinet" in r["messages"][0]
    assert during.answer_forgotten_check(v)["can_still_say"] is False


def test_step7_is_fully_spoken_no_buttons():
    v = new_visit()
    during.match_span(v, LONG, 30)
    during.finish_listening(v)
    # vague -> one clarifying question, the spoken answer becomes a point
    assert during.route_question(v, "J'ai oublié un truc")["kind"] == "clarify"
    assert during.route_question(v, "demander un arrêt de travail")["kind"] == "point_added"
    # "il en a parlé" naming the point -> covered directly
    r = during.route_question(v, "Il en a parlé, de la fatigue")
    assert r["kind"] == "covered" and item(v, "épuisée")["status"] == "covered_by_member"
    # without naming it -> Mo asks which one, she answers orally
    assert during.route_question(v, "Le médecin en a parlé")["kind"] == "clarify"
    r = during.route_question(v, "la durée, depuis des mois")
    assert r["kind"] == "covered" and item(v, "plusieurs mois")["status"] == "covered_by_member"
    # leaving the office is said, not tapped
    assert during.route_question(v, "Je suis sortie du cabinet")["kind"] == "left_office" and v["left_office"]
    assert during.route_question(v, "Est-ce que j'ai oublié quelque chose ?")["kind"] == "forgotten_check"


def test_step7_is_fully_spoken_no_buttons_en():
    v = during.begin(use_demo_brief=True, end_in_seconds=90, lang="en-US")
    during.give_consent(v, True, True)
    during.press_start(v)
    during.match_span(v, "The doctor asks where it hurts and I explain it bothers me when bending down to pick something up from the floor.", 30)
    during.finish_listening(v)
    # vague -> one clarifying question in English, the spoken answer becomes a point
    r = during.route_question(v, "I forgot something")
    assert r["kind"] == "clarify" and "What did you forget?" in r["messages"][0]
    r = during.route_question(v, "ask for a sick note")
    assert r["kind"] == "point_added" and "Noted." in r["messages"][0]
    # "the doctor mentioned" naming the point -> covered directly
    r = during.route_question(v, "The doctor already talked about the fatigue")
    assert r["kind"] == "covered" and item(v, "exhausted")["status"] == "covered_by_member"
    # without naming it -> Mo asks which one in English, she answers orally
    r = during.route_question(v, "The doctor mentioned it")
    assert r["kind"] == "clarify" and "Which item are you referring to?" in r["messages"][0]
    r = during.route_question(v, "the duration, for several months")
    assert r["kind"] == "covered" and item(v, "several months")["status"] == "covered_by_member"
    # leaving the office is said in English, not tapped
    r = during.route_question(v, "I've left the office")
    assert r["kind"] == "left_office" and v["left_office"] and "follow-up note" in r["messages"][0]
    assert during.route_question(v, "Did I forget anything?")["kind"] == "forgotten_check"


def test_loads_checklist_from_before_brief_over_escalations():
    state = agent.load_state()
    state["escalations"] = [
        {
            "id": "esc_1",
            "patient_words": [{"clinical_phrase": "old escalation", "member_said": "old escalation symptom"}],
            "not_specified": ["old gap"],
        }
    ]
    state["before"]["brief"] = {
        "brief_id": "brf_1",
        "main_complaint": "Progressive lower back pain",
        "patient_words": [
            {
                "clinical_phrase": "progressive lower back pain over several months",
                "member_said": "my back pain has been getting worse over recent months",
            },
            {
                "clinical_phrase": "loss of appetite",
                "member_said": "I just don't have much of an appetite",
            },
        ],
        "not_specified": ["exact localisation of back pain"],
    }
    agent.save_state(state)

    v = during.begin(use_demo_brief=True, lang="en-US")
    assert v["brief_source"] == "brief"
    assert v["state"] == "LOAD_CHECKLIST"
    texts = [i["text"] for i in v["checklist"]]
    assert "my back pain has been getting worse over recent months" in texts
    assert "I just don't have much of an appetite" in texts
    assert "exact localisation of back pain" in texts
    assert "old escalation symptom" not in texts
    assert "for several months" not in texts

    back_item = item(v, "back pain")
    appetite_item = item(v, "appetite")
    ns_item = item(v, "localisation")
    assert back_item["source"] == "patient_words" and back_item["priority"] == "high"
    assert appetite_item["source"] == "patient_words" and appetite_item["priority"] == "normal"
    assert ns_item["source"] == "not_specified" and ns_item["priority"] == "normal"


def test_latest_brief_falls_back_to_escalations_when_before_brief_empty():
    esc_brief = {
        "id": "esc_fallback",
        "patient_words": [{"clinical_phrase": "dizziness", "member_said": "dizzy for 3 weeks"}],
        "not_specified": [],
    }
    state = agent.load_state()
    state["escalations"] = [esc_brief]

    # Empty before brief -> falls back to escalation
    state["before"]["brief"] = {"brief_id": "brf_empty", "patient_words": [], "not_specified": []}
    assert during._latest_brief(state) is esc_brief

    # None before brief -> falls back to escalation
    state["before"]["brief"] = None
    assert during._latest_brief(state) is esc_brief

    # Before brief with only not_specified -> still preferred over escalation
    ns_only = {"brief_id": "brf_ns", "patient_words": [], "not_specified": ["exact onset date"]}
    state["before"]["brief"] = ns_only
    assert during._latest_brief(state) is ns_only


def test_set_lang_refreshes_demo_checklist_before_listening_and_preserves_slots():
    v = during.begin(use_demo_brief=True)
    assert v["lang"] == "fr"
    initial_slot_keys = [i["slot_key"] for i in v["checklist"] if i["source"] == "slot"]
    initial_slot_texts_fr = [i["text"] for i in v["checklist"] if i["source"] == "slot"]
    expected_en_map = dict(during._slot_questions("en"))
    expected_fr_map = dict(during._slot_questions("fr"))
    assert initial_slot_keys
    assert initial_slot_texts_fr == [expected_fr_map[k] for k in initial_slot_keys]
    assert any("plusieurs mois" in i["text"] for i in v["checklist"])

    # Switch FR -> EN in LOAD_CHECKLIST: translates demo items AND slot items while preserving slot_keys
    res = during.set_lang(v, "en-US")
    assert res is v
    assert v["lang"] == "en-US"
    texts = [i["text"] for i in v["checklist"]]
    assert "for several months" in texts
    assert "I am exhausted all the time" in texts
    assert "depuis plusieurs mois" not in texts
    assert [i["slot_key"] for i in v["checklist"] if i["source"] == "slot"] == initial_slot_keys
    assert [i["text"] for i in v["checklist"] if i["source"] == "slot"] == [
        expected_en_map[k] for k in initial_slot_keys
    ]

    # Switch EN -> FR in CONSENT_GIVEN (still no spans)
    during.give_consent(v, True, True)
    assert v["state"] == "CONSENT_GIVEN"
    during.set_lang(v, "fr-FR")
    assert v["lang"] == "fr-FR"
    texts_fr = [i["text"] for i in v["checklist"]]
    assert "depuis plusieurs mois" in texts_fr
    assert "for several months" not in texts_fr
    assert [i["slot_key"] for i in v["checklist"] if i["source"] == "slot"] == initial_slot_keys
    assert [i["text"] for i in v["checklist"] if i["source"] == "slot"] == initial_slot_texts_fr

    # Empty lang defaults to en-US
    during.set_lang(v, "")
    assert v["lang"] == "en-US"
    assert any("for several months" in i["text"] for i in v["checklist"])
    assert [i["text"] for i in v["checklist"] if i["source"] == "slot"] == [
        expected_en_map[k] for k in initial_slot_keys
    ]


def test_localized_slot_questions_fr_and_en_and_state_lang_inheritance(monkeypatch):
    # Verify FR vs EN slot questions and slot_key metadata
    v_fr = during.begin(use_demo_brief=True, lang="fr-FR")
    fr_slots = [i for i in v_fr["checklist"] if i["source"] == "slot"]
    assert fr_slots and all(i.get("slot_key") for i in fr_slots)
    fr_site = next(i for i in fr_slots if i["slot_key"] == "site")
    assert fr_site["text"] == dict(during._slot_questions("fr"))["site"]
    assert "Where" not in fr_site["text"]

    v_en = during.begin(use_demo_brief=True, lang="en-US")
    en_slots = [i for i in v_en["checklist"] if i["source"] == "slot"]
    assert [i["slot_key"] for i in en_slots] == [i["slot_key"] for i in fr_slots]
    en_site = next(i for i in en_slots if i["slot_key"] == "site")
    assert en_site["text"] == dict(during._slot_questions("en"))["site"]
    assert en_site["text"] != fr_site["text"]

    # Inherit state["lang"] ONLY when lang=None; omitted lang keeps default "fr"
    state = agent.load_state()
    state["lang"] = "en"
    v_default = during.start_visit(state, use_demo_brief=True)
    assert v_default["lang"] == "fr"
    assert any("plusieurs mois" in i["text"] for i in v_default["checklist"])

    v_inherit_en = during.start_visit(state, use_demo_brief=True, lang=None)
    assert v_inherit_en["lang"] == "en"
    assert any("for several months" in i["text"] for i in v_inherit_en["checklist"])
    assert next(i for i in v_inherit_en["checklist"] if i.get("slot_key") == "site")["text"] == en_site["text"]

    state["lang"] = "fr"
    v_inherit_fr = during.start_visit(state, use_demo_brief=True, lang=None)
    assert v_inherit_fr["lang"] == "fr"
    assert any("plusieurs mois" in i["text"] for i in v_inherit_fr["checklist"])
    assert next(i for i in v_inherit_fr["checklist"] if i.get("slot_key") == "site")["text"] == fr_site["text"]

    # Verify agent.get_episode_slots is used when present
    custom_calls = []

    def fake_get_episode_slots(lang="en"):
        custom_calls.append(lang)
        if lang == "fr":
            return [("site", "Question FR personnalisée ?")]
        return [("site", "Custom EN question?")]

    monkeypatch.setattr(agent, "get_episode_slots", fake_get_episode_slots, raising=False)
    v_custom = during.begin(use_demo_brief=True, lang="fr-FR")
    site_item = next(i for i in v_custom["checklist"] if i.get("slot_key") == "site")
    assert site_item["text"] == "Question FR personnalisée ?"
    during.set_lang(v_custom, "en-US")
    assert site_item["text"] == "Custom EN question?"
    assert "fr" in custom_calls and "en" in custom_calls


def test_set_lang_preserves_checklist_when_listening_has_spans_or_real_brief():
    # Once listening / spans exist, set_lang updates lang but never overwrites checklist
    v = new_visit()
    assert v["lang"] == "fr"
    before_ids = [(i["id"], i["text"]) for i in v["checklist"]]
    during.set_lang(v, "en-US")
    assert v["lang"] == "en-US"
    assert [(i["id"], i["text"]) for i in v["checklist"]] == before_ids

    during.match_span(v, "Ça dure depuis plusieurs mois.", 15)
    after_span = [(i["id"], i["text"], i["status"]) for i in v["checklist"]]
    during.set_lang(v, "fr-FR")
    assert v["lang"] == "fr-FR"
    assert [(i["id"], i["text"], i["status"]) for i in v["checklist"]] == after_span

    # Even if state were CONSENT_GIVEN with non-empty spans, checklist is preserved
    v["state"] = "CONSENT_GIVEN"
    during.set_lang(v, "en-US")
    assert [(i["id"], i["text"], i["status"]) for i in v["checklist"]] == after_span

    # Real Before brief is never replaced with demo items on set_lang,
    # while untouched empty-episode slot items still translate cleanly.
    state = agent.load_state()
    state["before"]["brief"] = {
        "patient_words": [{"clinical_phrase": "back pain", "member_said": "my back hurts"}],
        "not_specified": [],
    }
    agent.save_state(state)
    v_real = during.begin(use_demo_brief=True, lang="en-US")
    assert v_real["brief_source"] == "brief"
    site_before = next(i for i in v_real["checklist"] if i.get("slot_key") == "site")["text"]
    during.set_lang(v_real, "fr-FR")
    assert v_real["lang"] == "fr-FR"
    assert any(i["text"] == "my back hurts" for i in v_real["checklist"])
    assert not any("plusieurs mois" in i["text"] for i in v_real["checklist"])
    site_after = next(i for i in v_real["checklist"] if i.get("slot_key") == "site")["text"]
    assert site_after == dict(during._slot_questions("fr"))["site"]
    assert site_after != site_before


def test_bilingual_matching_camille_before_brief_en_items_fr_speech():
    state = agent.load_state()
    state["before"]["brief"] = {
        "brief_id": "brf_camille_en",
        "patient_words": [
            {"clinical_phrase": "lower back pain", "member_said": "lower back pain getting worse over recent months"},
            {"clinical_phrase": "loss of appetite", "member_said": "I just don't have much of an appetite"},
            {"clinical_phrase": "weight loss", "member_said": "unintentional weight loss over recent months"},
            {"clinical_phrase": "fever", "member_said": "no fever"},
            {"clinical_phrase": "night sweats", "member_said": "night sweats"},
            {"clinical_phrase": "nausea", "member_said": "nausea"},
            {"clinical_phrase": "penicillin allergy", "member_said": "allergic to penicillin"},
            {"clinical_phrase": "evening ache", "member_said": "ache worse in the evening"},
        ],
        "not_specified": [],
    }
    agent.save_state(state)

    v = during.begin(lang="en-US")
    during.give_consent(v, True, True)
    during.press_start(v)

    during.match_span(v, "J'ai mal dans le bas du dos depuis plusieurs mois.", 10)
    assert item(v, "lower back pain")["status"] == "covered"
    assert "bas du dos" in item(v, "lower back pain")["quote"]

    during.match_span(v, "Je n'ai plus beaucoup d'appétit en ce moment.", 20)
    assert item(v, "appetite")["status"] == "covered"

    during.match_span(v, "J'ai perdu quatre kilos et j'ai maigri ces derniers mois.", 30)
    assert item(v, "weight loss")["status"] == "covered"

    during.match_span(v, "Je n'ai pas de fièvre, mais je transpire la nuit.", 40)
    assert item(v, "no fever")["status"] == "covered"
    assert item(v, "night sweats")["status"] == "covered"

    during.match_span(v, "J'ai aussi eu des nausées et je suis allergique à la pénicilline.", 50)
    assert item(v, "nausea")["status"] == "covered"
    assert item(v, "allergic to penicillin")["status"] == "covered"

    during.match_span(v, "La douleur est pire le soir.", 60)
    assert item(v, "evening")["status"] == "covered"


def test_bilingual_matching_camille_before_brief_fr_items_en_speech_and_no_false_positives():
    state = agent.load_state()
    state["before"]["brief"] = {
        "brief_id": "brf_camille_fr",
        "patient_words": [
            {"clinical_phrase": "lombalgie", "member_said": "douleur dans le bas du dos"},
            {"clinical_phrase": "perte d'appétit", "member_said": "perte d'appétit"},
            {"clinical_phrase": "amaigrissement", "member_said": "perte de poids"},
            {"clinical_phrase": "fièvre", "member_said": "fièvre"},
            {"clinical_phrase": "sueurs nocturnes", "member_said": "sueurs la nuit"},
            {"clinical_phrase": "allergie pénicilline", "member_said": "allergie à la pénicilline"},
            {"clinical_phrase": "nausées", "member_said": "nausées"},
            {"clinical_phrase": "douleur vespérale", "member_said": "mal le soir"},
        ],
        "not_specified": [],
    }
    agent.save_state(state)

    v = during.begin(lang="fr-FR")
    during.give_consent(v, True, True)
    during.press_start(v)

    # Guard against short-stem false positives (dosage/dossier vs dos, aller vs allergie,
    # maladie vs mal, base vs bas, transports vs transpir)
    during.match_span(
        v,
        "Le docteur vérifie le dosage dans le dossier et va aller voir la maladie de base dans les transports.",
        10,
    )
    for needle in ("bas du dos", "sueurs la nuit", "pénicilline", "mal le soir"):
        assert item(v, needle)["status"] in ("open", "not_raised")

    during.match_span(v, "My lower back hurts and aches in the evening.", 20)
    assert item(v, "bas du dos")["status"] == "covered"
    assert item(v, "mal le soir")["status"] == "covered"

    during.match_span(v, "I have lost weight and have almost no appetite lately.", 30)
    assert item(v, "perte de poids")["status"] == "covered"
    assert item(v, "perte d'appétit")["status"] == "covered"

    during.match_span(v, "No fever, some sweating at night, mild nausea, and a penicillin allergy.", 40)
    assert item(v, "fièvre")["status"] == "covered"
    assert item(v, "sueurs la nuit")["status"] == "covered"
    assert item(v, "nausées")["status"] == "covered"
    assert item(v, "pénicilline")["status"] == "covered"
