"""Tests for the During doctor_transcript / Mo chime-in feature."""
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import agent
import app as app_module
from seed_camille import build_camille_state


def _fake_response(content_blocks, stop_reason="end_turn", in_tok=120, out_tok=45):
    return SimpleNamespace(
        content=content_blocks,
        stop_reason=stop_reason,
        usage=SimpleNamespace(input_tokens=in_tok, output_tokens=out_tok),
    )


def _text_block(text: str):
    return SimpleNamespace(type="text", text=text)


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


class DuringTranscriptTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.orig_state_file = agent.STATE_FILE
        agent.STATE_FILE = Path(self.tmp.name) / "state.json"
        agent.save_state(build_camille_state())

    def tearDown(self):
        agent.STATE_FILE = self.orig_state_file
        self.tmp.cleanup()

    def test_mo_visit_share_uses_active_memory_and_enforces_guardrails(self):
        fake = FakeAnthropicClient([
            _fake_response([
                _text_block(
                    "From your saved memory, back pain started mild on Jul 14 and worsened by Nov 08, "
                    "alongside recurring cough (Aug 19) and unintentional weight loss (Nov 08)."
                )
            ])
        ])
        with patch.object(agent, "_get_client", return_value=fake):
            out = agent.generate_mo_visit_share(
                transcript="Doctor: When did the back pain start?\nCamille: Mo, share please.",
                prompt_text="Mo, share please.",
                lang="en-US",
            )

        self.assertIn("Jul 14", out["text"])
        self.assertGreater(len(out["referenced_memory_ids"]), 0)
        self.assertEqual(len(fake.calls), 1)

        sys_prompt = fake.calls[0]["system"]
        self.assertIn("NEVER diagnose, assume, decide, or advise", sys_prompt)
        self.assertIn("English", sys_prompt)
        self.assertIn("Back pain", sys_prompt)
        # Resolved temporary memory (Aug 19 throat irritation) should NOT appear in Active Longitudinal Memory
        active_section = sys_prompt.split("## Active Longitudinal Memory", 1)[1].split("## ", 1)[0]
        self.assertNotIn("train AC", active_section)

        # Trace & token totals persisted
        st = agent.load_state()
        self.assertEqual(st["traces"][0]["tool_calls"][0]["name"], "mo_visit_share")

    def test_mo_visit_share_french_and_empty_fallback(self):
        fake = FakeAnthropicClient([_fake_response([_text_block("")])])
        with patch.object(agent, "_get_client", return_value=fake):
            out = agent.generate_mo_visit_share(
                transcript="Doctor: Avez-vous des allergies ?\nCamille: Mo, partage s'il te plaît.",
                prompt_text="Mo, partage s'il te plaît.",
                lang="fr-FR",
            )

        self.assertIn("French", fake.calls[0]["system"])
        self.assertIn("mémoire", out["text"])

    def test_api_route_mo_visit_share(self):
        fake = FakeAnthropicClient([
            _fake_response([_text_block("Noted on Oct 16: noticeable loss of appetite over recent weeks.")])
        ])
        req = app_module.MoVisitShareRequest(
            transcript="Doctor: Any appetite changes?\nCamille: Mo, chime in.",
            prompt_text="Mo, chime in.",
            lang="en-US",
        )
        with patch.object(agent, "_get_client", return_value=fake):
            res = app_module.api_mo_visit_share(req)
        self.assertIn("Oct 16", res["text"])

    def test_visit_summary_prompt_distinguishes_mo_memory_lines(self):
        self.assertIn("Mo (from memory):", agent.VISIT_SYSTEM_PROMPT)
        self.assertIn("Never attribute them to the doctor", agent.VISIT_SYSTEM_PROMPT)

    def test_conclude_visit_saves_summary_and_transcript_to_memory(self):
        transcript = (
            "When did the back pain start? Around July on the lower right side. "
            "Let's order a full blood panel and chest X-ray this week and follow up in two weeks."
        )
        fake = FakeAnthropicClient([
            _fake_response(
                [
                    SimpleNamespace(
                        type="tool_use",
                        id="tu_v1",
                        name="record_visit_summary",
                        input={
                            "title": "Oncology consult: lower right back pain",
                            "summary": "Reviewed back pain starting in July and ordered a blood panel and chest X-ray.",
                            "key_findings": ["Lower right back pain since July"],
                            "plan_and_medications": ["Full blood panel and chest X-ray ordered"],
                            "follow_ups": ["Follow-up visit in two weeks"],
                        },
                    )
                ],
                stop_reason="tool_use",
            ),
            _fake_response(
                [_text_block("Saved your appointment summary and transcript to your history.")],
                stop_reason="end_turn",
            ),
        ])
        with patch.object(agent, "_get_client", return_value=fake):
            out = agent.summarize_doctor_visit(
                transcript=transcript,
                appointment_date="2027-01-13",
                doctor_name="Dr. Lucas Picard",
                specialty="Oncologist",
            )

        visit = out["visit"]
        state = out["state"]
        self.assertIn("memory_id", visit)
        visit_mem = next((m for m in state["memories"] if m["id"] == visit["memory_id"]), None)
        self.assertIsNotNone(visit_mem)
        self.assertEqual(visit_mem["category"], "doctor_visit")
        self.assertEqual(visit_mem["visit_id"], visit["id"])
        self.assertEqual(visit_mem["visit_title"], "Oncology consult: lower right back pain")
        self.assertIn("ordered a blood panel", visit_mem["visit_summary"])
        self.assertEqual(visit_mem["transcript"], transcript)

        # Deleting the user's copy of the visit also erases the linked transcript memory
        deleted = agent.delete_my_copy(visit["id"])
        remaining_ids = [m["id"] for m in deleted["state"]["memories"]]
        self.assertNotIn(visit["memory_id"], remaining_ids)


if __name__ == "__main__":
    unittest.main()
