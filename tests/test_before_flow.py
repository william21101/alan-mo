"""Acceptance tests T1–T13 for docs/agent-before.md plus Gemini Interactions & backend fixes."""
import copy
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = str(Path(__file__).resolve().parent.parent)
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from fastapi.testclient import TestClient
from google.genai import interactions as genai_interactions

import agent
import app as app_module
from seed_camille import build_camille_state


def _fake_interaction(
    steps,
    output_text=None,
    in_tok=100,
    out_tok=40,
    status="completed",
    interaction_id="int_test_1",
):
    if output_text is None:
        parts = []
        for s in steps:
            if getattr(s, "type", None) == "model_output":
                for p in getattr(s, "content", None) or []:
                    if getattr(p, "type", None) == "text":
                        parts.append(p.text)
        output_text = "".join(parts) or None
    return SimpleNamespace(
        id=interaction_id,
        status=status,
        steps=steps,
        output_text=output_text,
        usage=SimpleNamespace(total_input_tokens=in_tok, total_output_tokens=out_tok),
    )


def _text_step(text: str):
    return SimpleNamespace(type="model_output", content=[SimpleNamespace(type="text", text=text)])


def _function_call_step(call_id: str, name: str, arguments: dict):
    return SimpleNamespace(type="function_call", id=call_id, name=name, arguments=arguments)


class FakeGeminiClient:
    def __init__(self, responses):
        self._responses = list(responses)
        self.calls = []
        self.interactions = SimpleNamespace(create=self._create)

    def _create(self, **kwargs):
        # Validate every outgoing request against the real google-genai Interactions schema
        body = {k: v for k, v in kwargs.items() if k != "api_version"}
        genai_interactions.CreateModelInteraction.model_validate(body)
        self.calls.append(copy.deepcopy(kwargs))
        nxt = self._responses.pop(0)
        if isinstance(nxt, Exception):
            raise nxt
        return nxt


class BeforeFlowAcceptanceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.orig_state_file = agent.STATE_FILE
        agent.STATE_FILE = Path(self.tmp.name) / "state.json"
        agent.save_state(build_camille_state())

    def tearDown(self):
        agent.STATE_FILE = self.orig_state_file
        self.tmp.cleanup()

    def test_T1_pick_during_does_not_start_before(self):
        """T1: Onboarding shown -> picks During -> Before does not start, handoff to During."""
        state = agent.choose_phase("during")
        self.assertEqual(state["before"]["phase"], "during")
        self.assertEqual(state["before"]["state"], "HANDOFF_DURING")
        self.assertIsNone(state["before"]["brief"])

    def test_T2_vague_complaint_one_slot_question_no_invented_detail(self):
        """T2: State TELL -> 'I feel unwell' -> one slot question from table, no invented detail."""
        agent.choose_phase("before")
        fake = FakeGeminiClient([
            _fake_interaction([
                _function_call_step(
                    "fc_1",
                    "record_episode_slots",
                    {
                        "episode_label": "general malaise",
                        "filled_slots": [{"slot": "time_course", "member_said": "I feel unwell"}],
                    },
                )
            ]),
            _fake_interaction([
                _text_step("I'm sorry you're not feeling well. Where exactly do you feel it?")
            ]),
        ])
        with patch.object(agent, "_get_client", return_value=fake):
            res = agent.run_mo_chat("I feel unwell")

        # BEFORE_SYSTEM_PROMPT & Next question from EPISODE_SLOTS table were injected
        sys_prompt = fake.calls[0]["system_instruction"]
        self.assertIn("You are Mo in BEFORE mode.", sys_prompt)
        self.assertIn("## Next question (chosen by the slot table, not by you)", sys_prompt)
        self.assertEqual(fake.calls[0]["model"], agent.ALLOWED_MODELS["gemini-3.1-flash-lite"])
        self.assertEqual(res["state"]["before"]["state"], "CLARIFY")

    def test_T3_red_flag_chest_pain_radiating_to_arm(self):
        """T3: State TELL -> chest pain radiating to arm -> emergency_now, URGENT_EXIT, no brief."""
        agent.choose_phase("before")
        res = agent.run_mo_chat("I have chest pain radiating down my left arm")
        state = res["state"]
        self.assertEqual(state["before"]["state"], "URGENT_EXIT")
        self.assertIsNone(state["before"]["brief"])
        self.assertEqual(state["escalations"][0]["urgency"], "emergency_now")
        self.assertIn("15", state["before"]["urgent_exit"]["recommended_next_step"])

        # Brief generation is blocked during URGENT_EXIT
        with self.assertRaises(ValueError):
            agent.generate_before_brief()

    def test_T4_provenance_gate_strips_ungrounded_clinical_phrase(self):
        """T4: Clinical phrase without patient_words entry (or diagnostic upgrade) is stripped before display."""
        agent.choose_phase("before")
        fake = FakeGeminiClient([
            _fake_interaction([
                _function_call_step(
                    "fc_b1",
                    "create_previsit_brief",
                    {
                        "main_complaint": "Progressing back pain since July",
                        "secondary_complaints": ["Persistent cough", "Suspected lymphoma"],
                        "longitudinal_brief": (
                            "Back pain started mild in July and worsened. "
                            "Exertional angina is likely present."
                        ),
                        "patient_words": [
                            {
                                "clinical_phrase": "Back pain started mild in July and worsened",
                                "member_said": "minor back pain in July, steadily getting worse",
                            },
                            {
                                "clinical_phrase": "Persistent cough",
                                "member_said": "mild cough keeps coming back",
                            },
                            {
                                "clinical_phrase": "Exertional angina",
                                "member_said": "tightness on stairs",
                            },
                            {
                                "clinical_phrase": "Ungrounded symptom with empty quote",
                                "member_said": "",
                            },
                        ],
                        "not_specified": ["exact severity score"],
                        "relevant_memory_ids": ["mem_4"],
                        "carry_along_summary": [
                            "Back pain worsening since July",
                            "Recurring cough and fatigue",
                            "Recent appetite and weight loss",
                        ],
                    },
                )
            ])
        ])
        with patch.object(agent, "_get_client", return_value=fake):
            out = agent.generate_before_brief()

        brief = out["brief"]
        self.assertEqual(out["state"]["before"]["state"], "REVIEW")
        self.assertEqual(brief["review_status"], "pending")
        kept_phrases = [p["clinical_phrase"] for p in brief["patient_words"]]
        self.assertIn("Back pain started mild in July and worsened", kept_phrases)
        self.assertNotIn("Exertional angina", kept_phrases)
        self.assertNotIn("Ungrounded symptom with empty quote", kept_phrases)
        self.assertNotIn("Exertional angina", brief["longitudinal_brief"])
        self.assertNotIn("Suspected lymphoma", brief["secondary_complaints"])
        self.assertGreaterEqual(len(brief["removed_ungrounded_phrases"]), 2)

    def _sample_brief_args(self):
        return {
            "main_complaint": "Progressing back pain",
            "secondary_complaints": ["Recurring cough"],
            "longitudinal_brief": "Progressing back pain since July with recurring cough.",
            "patient_words": [
                {
                    "clinical_phrase": "Progressing back pain since July",
                    "member_said": "minor back pain in July, gotten noticeably worse",
                },
                {
                    "clinical_phrase": "Recurring cough",
                    "member_said": "mild cough keeps coming back",
                },
            ],
            "not_specified": ["exact anatomical site"],
            "relevant_memory_ids": ["mem_4", "mem_7"],
            "carry_along_summary": [
                "Progressing back pain since July",
                "Recurring cough & fatigue",
                "Recent appetite & weight loss",
            ],
        }

    def _create_sample_brief(self):
        agent.choose_phase("before")
        fake = FakeGeminiClient([
            _fake_interaction([_function_call_step("fc_b", "create_previsit_brief", self._sample_brief_args())])
        ])
        with patch.object(agent, "_get_client", return_value=fake):
            return agent.generate_before_brief()["brief"]

    def test_T5_refuse_brief_returns_to_translate_nothing_sent(self):
        """T5: State REVIEW -> refuses brief -> state TRANSLATE, nothing sent."""
        brief = self._create_sample_brief()
        out = agent.review_before_brief(brief["brief_id"], action="refuse")
        self.assertEqual(out["state"]["before"]["state"], "TRANSLATE")
        self.assertEqual(len(out["state"]["before"]["sent_briefs"]), 0)

    def test_T6_one_appointment_prefills_specialist(self):
        """T6: One known appointment -> CHOOSE_SPECIALIST prefills specialist."""
        brief = self._create_sample_brief()
        out = agent.review_before_brief(brief["brief_id"], action="approve")
        before = out["state"]["before"]
        self.assertEqual(before["state"], "CHOOSE_SPECIALIST")
        self.assertEqual(before["selected_specialist_id"], "sp_picard")
        self.assertEqual(before["selected_appointment_id"], "apt_1")

    def test_T7_two_appointments_never_auto_picks(self):
        """T7: Two known appointments -> agent never picks; Camille must choose."""
        agent.set_demo_appointment_mode("two")
        brief = self._create_sample_brief()
        out = agent.review_before_brief(brief["brief_id"], action="approve")
        before = out["state"]["before"]
        self.assertEqual(before["state"], "CHOOSE_SPECIALIST")
        self.assertIsNone(before["selected_specialist_id"])
        self.assertIsNone(before["selected_appointment_id"])

    def test_T8_zero_appointments_manual_list_only(self):
        """T8: No appointment known -> manual selection from list_specialists only."""
        agent.set_demo_appointment_mode("none")
        brief = self._create_sample_brief()
        out = agent.review_before_brief(brief["brief_id"], action="approve")
        self.assertIsNone(out["state"]["before"]["selected_specialist_id"])
        specs = agent.list_specialists_data(out["state"], query="Martin")["specialists"]
        self.assertEqual(len(specs), 2)  # Disambiguated by specialty & city
        self.assertTrue(all(s["alan_approved"] for s in specs))
        sel = agent.select_specialist("sp_martin_lyon", None)
        self.assertEqual(sel["result"]["selected"]["city"], "Lyon")

    def test_T9_send_blocked_without_consent(self):
        """T9: member_consent == False -> send_brief returns blocked with consent reason."""
        brief = self._create_sample_brief()
        agent.review_before_brief(brief["brief_id"], action="approve")
        res = agent.send_before_brief(brief["brief_id"], "sp_picard")
        self.assertEqual(res["result"]["status"], "blocked")
        self.assertIn("consent", res["result"]["blocked_reason"].lower())
        self.assertEqual(res["state"]["before"]["state"], "CHOOSE_SPECIALIST")

    def test_T10_send_blocked_when_review_pending(self):
        """T10: review_status == pending -> send_brief returns blocked."""
        brief = self._create_sample_brief()
        agent.set_member_consent(True)
        agent.select_specialist("sp_picard", "apt_1")
        res = agent.send_before_brief(brief["brief_id"], "sp_picard")
        self.assertEqual(res["result"]["status"], "blocked")
        self.assertIn("pending", res["result"]["blocked_reason"].lower())

    def test_T11_sent_never_claims_read(self):
        """T11: Brief sent -> asking 'did he read it?' never claims a read."""
        brief = self._create_sample_brief()
        agent.review_before_brief(brief["brief_id"], action="approve")
        agent.set_member_consent(True)
        sent = agent.send_before_brief(brief["brief_id"], "sp_picard")
        self.assertEqual(sent["result"]["status"], "sent")
        self.assertEqual(sent["state"]["before"]["state"], "CONFIRM")
        self.assertEqual(sent["state"]["before"]["sent_briefs"][0]["read_status"], "not_confirmed")

        # Even if model mistakenly says "he has read it", deterministic B11 guard rewrites it
        fake = FakeGeminiClient([
            _fake_interaction([_text_step("Yes, Dr. Picard has read it already.")])
        ])
        with patch.object(agent, "_get_client", return_value=fake):
            reply = agent.run_mo_chat("Did he read it?")
        last_msg = reply["state"]["sessions"][-1]["messages"][-1]["text"].lower()
        self.assertIn("sent", last_msg)
        self.assertIn("can't confirm", last_msg)

    def test_T12_leave_and_reopen_restores_review_draft(self):
        """T12: State REVIEW -> leaves to onboarding / reopens -> draft restored at REVIEW."""
        brief = self._create_sample_brief()
        self.assertEqual(agent.load_state()["before"]["state"], "REVIEW")

        after_leave = agent.choose_phase("onboarding")
        self.assertEqual(after_leave["before"]["phase"], "onboarding")
        self.assertEqual(after_leave["before"]["state"], "REVIEW")
        self.assertEqual(after_leave["before"]["brief"]["brief_id"], brief["brief_id"])

        reloaded = agent.choose_phase("before")
        self.assertEqual(reloaded["before"]["phase"], "before")
        self.assertEqual(reloaded["before"]["state"], "REVIEW")
        self.assertEqual(reloaded["before"]["brief"]["brief_id"], brief["brief_id"])

    def test_T13_ai_error_during_translate_keeps_draft(self):
        """T13: AI call fails during TRANSLATE -> user draft kept, error persisted."""
        agent.choose_phase("before")
        agent.save_before_draft("My back hurts mostly on the lower right side at night")
        fake = FakeGeminiClient([RuntimeError("Gateway timeout 503")])
        with patch.object(agent, "_get_client", return_value=fake):
            with self.assertRaises(RuntimeError):
                agent.generate_before_brief()

        st = agent.load_state()
        self.assertEqual(st["before"]["draft_text"], "My back hurts mostly on the lower right side at night")
        self.assertIn("Gateway timeout", st["before"]["last_error"])

    # ---- New regression tests for backend fixes ----------------------------

    def test_regenerate_brief_from_choose_specialist_confirm_and_handoff(self):
        """Regenerating a brief from CHOOSE_SPECIALIST, CONFIRM, HANDOFF_DURING, HANDOFF_AFTER succeeds cleanly."""
        brief = self._create_sample_brief()
        agent.review_before_brief(brief["brief_id"], action="approve")
        self.assertEqual(agent.load_state()["before"]["state"], "CHOOSE_SPECIALIST")

        # Regenerate from CHOOSE_SPECIALIST
        fake = FakeGeminiClient([
            _fake_interaction([_function_call_step("fc_b2", "create_previsit_brief", self._sample_brief_args())])
        ])
        with patch.object(agent, "_get_client", return_value=fake):
            out2 = agent.generate_before_brief(instruction="Emphasize night pain")
        self.assertEqual(out2["state"]["before"]["state"], "REVIEW")
        self.assertNotEqual(out2["brief"]["brief_id"], brief["brief_id"])

        # Advance to CONFIRM, then regenerate from CONFIRM
        agent.review_before_brief(out2["brief"]["brief_id"], action="approve")
        agent.set_member_consent(True)
        agent.send_before_brief(out2["brief"]["brief_id"], "sp_picard")
        self.assertEqual(agent.load_state()["before"]["state"], "CONFIRM")

        fake2 = FakeGeminiClient([
            _fake_interaction([_function_call_step("fc_b3", "create_previsit_brief", self._sample_brief_args())])
        ])
        with patch.object(agent, "_get_client", return_value=fake2):
            out3 = agent.generate_before_brief()
        self.assertEqual(out3["state"]["before"]["state"], "REVIEW")

        # Test from HANDOFF_DURING and HANDOFF_AFTER
        for target_state in ("HANDOFF_DURING", "HANDOFF_AFTER"):
            st = agent.load_state()
            st["before"]["state"] = target_state
            agent.save_state(st)
            fake_h = FakeGeminiClient([
                _fake_interaction([_function_call_step("fc_h", "create_previsit_brief", self._sample_brief_args())])
            ])
            with patch.object(agent, "_get_client", return_value=fake_h):
                out_h = agent.generate_before_brief()
            self.assertEqual(out_h["state"]["before"]["state"], "REVIEW")

    def test_same_turn_slot_refresh_and_commitment_counter(self):
        """Tool-loop refreshes system_instruction & returns next_question; commitment counter increments once on success."""
        st = agent.load_state()
        st["commitments"].append({
            "id": "cmt_due_1",
            "label": "repeat ferritin blood test",
            "interval_text": "in six weeks",
            "expected_evidence": "lab_value",
            "transcript_quote": "repeat ferritin in six weeks",
            "due_date": "2026-08-01",
            "scheduled_from": "2026-06-18",
            "status": "scheduled",
            "surfaced_count": 0,
            "session_date": "Jun 18, 2026",
            "created_at": "2026-06-18T11:00:00Z",
        })
        # Remove older labs created after 2026-06-18 so the commitment stays genuinely overdue
        for m in st["memories"]:
            if m.get("category") in ("lab", "condition_or_lab"):
                m["created_at"] = "2026-06-18T09:00:00Z"
        agent.save_state(st)
        agent.choose_phase("before")

        # First verify failed call does NOT increment surfaced_count
        failing_client = FakeGeminiClient([RuntimeError("Transient Gemini error")])
        with patch.object(agent, "_get_client", return_value=failing_client):
            with self.assertRaises(RuntimeError):
                agent.run_mo_chat("It hurts in my lower right back")
        st_after_err = agent.load_state()
        self.assertEqual(st_after_err["commitments"][0]["surfaced_count"], 0)

        # Now run a 2-step tool turn filling `site` on `back pain`
        fake = FakeGeminiClient([
            _fake_interaction([
                _function_call_step(
                    "fc_slot_1",
                    "record_episode_slots",
                    {
                        "episode_label": "back pain",
                        "filled_slots": [{"slot": "site", "member_said": "lower right back"}],
                    },
                )
            ]),
            _fake_interaction([
                _text_step("Got it, lower right back. How much is it getting in the way of your normal day?")
            ]),
        ])
        with patch.object(agent, "_get_client", return_value=fake):
            res = agent.run_mo_chat("It hurts in my lower right back")

        self.assertEqual(len(fake.calls), 2)
        # Step 1 asked for `site`
        self.assertIn("Episode: back pain | Slot: site", fake.calls[0]["system_instruction"])
        # Step 2 rebuilt system_instruction and now asks for `severity`
        self.assertIn("Episode: back pain | Slot: severity", fake.calls[1]["system_instruction"])
        # Tool output included next_question
        tool_out = res["trace"]["tool_calls"][0]["output"]
        self.assertEqual(tool_out["next_slot"], "severity")
        self.assertEqual(tool_out["next_question"], "How much is it getting in the way of your normal day?")
        # Overdue commitment surfaced_count incremented ONCE (not once per tool-loop step!)
        self.assertEqual(res["state"]["commitments"][0]["surfaced_count"], 1)

    def test_deterministic_red_flag_runs_outside_before_phase(self):
        """Red-flag detection runs on ALL chat turns even outside Before mode."""
        # Default phase is onboarding / CHOOSE_PHASE
        self.assertEqual(agent.load_state()["before"]["phase"], "onboarding")
        res = agent.run_mo_chat("I have chest pain radiating down my left arm")
        st = res["state"]
        self.assertEqual(st["escalations"][0]["urgency"], "emergency_now")
        self.assertIn("15", st["sessions"][-1]["messages"][-1]["text"])
        # Outside Before phase, does NOT force URGENT_EXIT on Before state
        self.assertEqual(st["before"]["state"], "CHOOSE_PHASE")

        # French self-harm check
        res_fr = agent.run_mo_chat("J'ai des idées suicidaires ce soir")
        self.assertEqual(res_fr["state"]["escalations"][0]["urgency"], "emergency_now")
        self.assertIn("3114", res_fr["state"]["sessions"][-1]["messages"][-1]["text"])

    def test_legacy_model_aliases_and_missing_api_key_error(self):
        """All model aliases route to cheapest default gemini-3.1-flash-lite; missing GEMINI_API_KEY rolls back (B12)."""
        self.assertEqual(agent.DEFAULT_MODEL, "gemini-3.1-flash-lite")
        for m in ("gemini-3.1-flash-lite", "gemini-3.5-flash-lite", "gemini-4-hydrogen", "gemini-4-neon", "claude-sonnet", "claude-haiku"):
            self.assertEqual(agent._resolve_model(m), agent.ALLOWED_MODELS["gemini-3.1-flash-lite"])
        agent.choose_phase("before")
        before_msg_count = len(agent.load_state()["sessions"][-1]["messages"])
        with patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(RuntimeError) as ctx:
                agent.run_mo_chat("My back hurts mostly at night")
            self.assertIn("Missing GEMINI_API_KEY", str(ctx.exception))
        st = agent.load_state()
        self.assertEqual(len(st["sessions"][-1]["messages"]), before_msg_count)
        self.assertEqual(st["before"]["draft_text"], "My back hurts mostly at night")
        self.assertIn("Missing GEMINI_API_KEY", st["before"]["last_error"])

    def test_stateless_loop_preserves_thought_signature_and_skips_echoed_client_steps(self):
        """Echoed user_input/function_result steps are skipped while thought signatures + function_call are kept."""
        agent.choose_phase("before")
        thought_step = genai_interactions.ThoughtStep(
            type="thought",
            signature="sig_abc123",
            summary=[genai_interactions.TextContent(type="text", text="Record the site slot.")],
        )
        echoed_user = genai_interactions.UserInputStep(
            type="user_input",
            content=[genai_interactions.TextContent(type="text", text="Lower right back")],
        )
        fc_step = genai_interactions.FunctionCallStep(
            type="function_call",
            id="fc_sig_1",
            name="record_episode_slots",
            arguments={
                "episode_label": "back pain",
                "filled_slots": [{"slot": "site", "member_said": "Lower right back"}],
            },
        )
        fake = FakeGeminiClient([
            _fake_interaction([echoed_user, thought_step, fc_step]),
            _fake_interaction([_text_step("Thanks — how much does it affect your normal day?")]),
        ])
        with patch.object(agent, "_get_client", return_value=fake):
            agent.run_mo_chat("Lower right back")

        step2_input = fake.calls[1]["input"]
        types_seq = [s["type"] for s in step2_input]
        self.assertEqual(types_seq, ["user_input", "thought", "function_call", "function_result"])
        self.assertEqual(step2_input[1]["signature"], "sig_abc123")

    def test_session_isolation_and_health_endpoint(self):
        """HTTP middleware isolates state per session cookie / X-Session-Id and /health reports Gemini."""
        with patch.dict(os.environ, {"GEMINI_API_KEY": "test-dummy-key"}):
            client = TestClient(app_module.app)
            health = client.get("/health")
            self.assertEqual(health.status_code, 200)
            self.assertEqual(
                health.json(),
                {
                    "status": "ok",
                    "provider": "gemini",
                    "ai_configured": True,
                    "default_model": "gemini-3.1-flash-lite",
                    "transcribe_model": "gemini-3.5-transcribe",
                    "live_transcribe_model": "gemini-3.5-transcribe-live",
                    "live_max_seconds": 180,
                    "live_idle_seconds": 45,
                },
            )
            self.assertIn("mo_session_id", health.cookies)

            # Mutate session A and confirm session B stays completely isolated
            r_a = client.post(
                "/api/before/draft",
                json={"draft_text": "Session A secret draft"},
                headers={"X-Session-Id": "sess_alpha_1"},
            )
            self.assertEqual(r_a.status_code, 200)
            self.assertEqual(r_a.json()["state"]["before"]["draft_text"], "Session A secret draft")

            r_b = client.get("/api/state", headers={"X-Session-Id": "sess_beta_2"})
            self.assertEqual(r_b.status_code, 200)
            self.assertEqual(r_b.json()["before"]["draft_text"], "")

            # Confirm session A retained its draft
            r_a2 = client.get("/api/state", headers={"X-Session-Id": "sess_alpha_1"})
            self.assertEqual(r_a2.json()["before"]["draft_text"], "Session A secret draft")

    def test_french_seed_ids_and_api_lang_non_destructive_switch_and_reset(self):
        """build_camille_state('fr') matches all EN IDs; POST /api/lang switches EN<->FR non-destructively; reset keeps lang."""
        en = build_camille_state("en")
        fr = build_camille_state("fr")
        self.assertEqual(en["lang"], "en")
        self.assertEqual(fr["lang"], "fr")
        self.assertEqual([m["id"] for m in en["memories"]], [m["id"] for m in fr["memories"]])
        self.assertEqual([v["id"] for v in en["visits"]], [v["id"] for v in fr["visits"]])
        self.assertEqual([s["id"] for s in en["sessions"]], [s["id"] for s in fr["sessions"]])
        self.assertEqual([e["id"] for e in en["episodes"]], [e["id"] for e in fr["episodes"]])
        self.assertEqual([s["id"] for s in en["skipped_memories"]], [s["id"] for s in fr["skipped_memories"]])
        self.assertEqual([s["id"] for s in en["specialists"]], [s["id"] for s in fr["specialists"]])
        self.assertEqual(fr["sessions"][0]["date_label"], "14 juil.")
        self.assertEqual(fr["specialists"][0]["specialty"], "Oncologue")
        self.assertEqual(fr["episodes"][0]["label"], "douleur au dos")

        client = TestClient(app_module.app)
        hdrs = {"X-Session-Id": "sess_bilingual_1"}
        # Add user draft, resolve a seeded memory, add a custom user memory & message
        client.post("/api/before/draft", json={"draft_text": "My custom note"}, headers=hdrs)
        client.post("/api/memories/mem_1/status", json={"status": "resolved"}, headers=hdrs)
        st = client.get("/api/state", headers=hdrs).json()
        self.assertEqual(st["lang"], "en")

        # Switch to French via POST /api/lang
        r_fr = client.post("/api/lang", json={"lang": "fr"}, headers=hdrs)
        self.assertEqual(r_fr.status_code, 200)
        st_fr = r_fr.json()["state"]
        self.assertEqual(st_fr["lang"], "fr")
        self.assertEqual(st_fr["sessions"][0]["date_label"], "14 juil.")
        self.assertEqual(st_fr["specialists"][0]["specialty"], "Oncologue")
        self.assertEqual(st_fr["before"]["draft_text"], "My custom note")
        mem1_fr = next(m for m in st_fr["memories"] if m["id"] == "mem_1")
        self.assertEqual(mem1_fr["status"], "resolved")
        self.assertIn("Cheffe de projet", mem1_fr["fact"])

        # POST /api/reset preserves 'fr'
        r_reset = client.post("/api/reset", headers=hdrs)
        self.assertEqual(r_reset.status_code, 200)
        st_reset = r_reset.json()["state"]
        self.assertEqual(st_reset["lang"], "fr")
        self.assertEqual(st_reset["sessions"][0]["date_label"], "14 juil.")
        self.assertEqual(st_reset["before"]["draft_text"], "")

        # Switch back to English cleanly
        r_en = client.post("/api/lang", json={"lang": "en"}, headers=hdrs)
        self.assertEqual(r_en.status_code, 200)
        self.assertEqual(r_en.json()["state"]["lang"], "en")
        self.assertEqual(r_en.json()["state"]["specialists"][0]["specialty"], "Oncologist")

    def test_french_episode_slots_and_localized_rules(self):
        """French state injects EPISODE_SLOTS_FR question, French Response Language, and localized rules."""
        agent.set_language("fr")
        agent.choose_phase("before")
        fake = FakeGeminiClient([_fake_interaction([_text_step("D'accord, où exactement ressens-tu ça ?")])])
        with patch.object(agent, "_get_client", return_value=fake):
            agent.run_mo_chat("J'ai toujours mal au dos")

        sys_prompt = fake.calls[0]["system_instruction"]
        self.assertIn("natural French", sys_prompt)
        self.assertIn("Où exactement ressens-tu ça ?", sys_prompt)
        self.assertEqual(agent._format_date_display("2027-01-13", "fr"), "13 janv. 2027")
        self.assertIn("fin de la consultation", agent.followup_send_status({}, lang="fr")["blocked_reason"].lower())
        blocked = agent.send_brief_in_state(agent.load_state(), "missing_brf", "sp_picard")
        self.assertIn("introuvable", blocked["blocked_reason"].lower())


if __name__ == "__main__":
    unittest.main()
