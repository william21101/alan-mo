"""Acceptance tests T1-T18 from docs/agent-during.md (deterministic, no model call)."""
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
