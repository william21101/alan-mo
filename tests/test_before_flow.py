"""Acceptance tests T1–T13 for docs/agent-before.md (Before pre-visit flow)."""
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import agent
from seed_camille import build_camille_state


def _fake_response(content_blocks, stop_reason="end_turn", in_tok=100, out_tok=40):
    return SimpleNamespace(
        content=content_blocks,
        stop_reason=stop_reason,
        usage=SimpleNamespace(input_tokens=in_tok, output_tokens=out_tok),
    )


def _text_block(text: str):
    return SimpleNamespace(type="text", text=text)


def _tool_block(tool_id: str, name: str, tool_input: dict):
    return SimpleNamespace(type="tool_use", id=tool_id, name=name, input=tool_input)


class FakeAnthropicClient:
    def __init__(self, responses):
        self._responses = list(responses)
        self.calls = []
        self.messages = SimpleNamespace(create=self._create)

    def _create(self, **kwargs):
        self.calls.append(kwargs)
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
        fake = FakeAnthropicClient([
            _fake_response(
                [
                    _tool_block(
                        "tu_1",
                        "record_episode_slots",
                        {
                            "episode_label": "general malaise",
                            "filled_slots": [{"slot": "time_course", "member_said": "I feel unwell"}],
                        },
                    )
                ],
                stop_reason="tool_use",
            ),
            _fake_response(
                [_text_block("I'm sorry you're not feeling well. Where exactly do you feel it?")],
                stop_reason="end_turn",
            ),
        ])
        with patch.object(agent, "_get_client", return_value=fake):
            res = agent.run_mo_chat("I feel unwell")

        # BEFORE_SYSTEM_PROMPT & Next question from EPISODE_SLOTS table were injected
        sys_prompt = fake.calls[0]["system"]
        self.assertIn("You are Mo in BEFORE mode.", sys_prompt)
        self.assertIn("## Next question (chosen by the slot table, not by you)", sys_prompt)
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
        fake = FakeAnthropicClient([
            _fake_response(
                [
                    _tool_block(
                        "tu_b1",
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
                ],
                stop_reason="tool_use",
            )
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

    def _create_sample_brief(self):
        agent.choose_phase("before")
        fake = FakeAnthropicClient([
            _fake_response(
                [
                    _tool_block(
                        "tu_b",
                        "create_previsit_brief",
                        {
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
                        },
                    )
                ],
                stop_reason="tool_use",
            )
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
        fake = FakeAnthropicClient([
            _fake_response([_text_block("Yes, Dr. Picard has read it already.")], stop_reason="end_turn")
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
        fake = FakeAnthropicClient([RuntimeError("Gateway timeout 503")])
        with patch.object(agent, "_get_client", return_value=fake):
            with self.assertRaises(RuntimeError):
                agent.generate_before_brief()

        st = agent.load_state()
        self.assertEqual(st["before"]["draft_text"], "My back hurts mostly on the lower right side at night")
        self.assertIn("Gateway timeout", st["before"]["last_error"])


if __name__ == "__main__":
    unittest.main()
