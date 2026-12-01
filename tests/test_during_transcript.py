"""Tests for During transcript, Mo chime-in, visit summarization, and post-visit rules."""
import asyncio
import copy
import json
import os
import sys
import tempfile
import unittest
from datetime import timedelta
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
import during
from seed_camille import build_camille_state


def _fake_interaction(
    steps,
    output_text=None,
    in_tok=120,
    out_tok=45,
    status="completed",
    interaction_id="int_visit_1",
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
        body = {k: v for k, v in kwargs.items() if k != "api_version"}
        genai_interactions.CreateModelInteraction.model_validate(body)
        self.calls.append(copy.deepcopy(kwargs))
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
        fake = FakeGeminiClient([
            _fake_interaction([
                _text_step(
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

        sys_prompt = fake.calls[0]["system_instruction"]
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
        fake = FakeGeminiClient([_fake_interaction([_text_step("")])])
        with patch.object(agent, "_get_client", return_value=fake):
            out = agent.generate_mo_visit_share(
                transcript="Doctor: Avez-vous des allergies ?\nCamille: Mo, partage s'il te plaît.",
                prompt_text="Mo, partage s'il te plaît.",
                lang="fr-FR",
            )

        self.assertIn("French", fake.calls[0]["system_instruction"])
        self.assertIn("mémoire", out["text"])

    def test_api_route_mo_visit_share(self):
        fake = FakeGeminiClient([
            _fake_interaction([_text_step("Noted on Oct 16: noticeable loss of appetite over recent weeks.")])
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
        fake = FakeGeminiClient([
            _fake_interaction([
                _function_call_step(
                    "fc_v1",
                    "record_visit_summary",
                    {
                        "title": "Oncology consult: lower right back pain",
                        "summary": "Reviewed back pain starting in July and ordered a blood panel and chest X-ray.",
                        "key_findings": ["Lower right back pain since July"],
                        "plan_and_medications": ["Full blood panel and chest X-ray ordered"],
                        "follow_ups": ["Follow-up visit in two weeks"],
                    },
                )
            ]),
            _fake_interaction([
                _text_step("Saved your appointment summary and transcript to your history.")
            ]),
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

    # ---- New regression tests for backend fixes ----------------------------

    def test_evidence_exists_iso_created_at_and_lab_categories(self):
        """_evidence_exists compares ISO created_at (not noted_date) and accepts lab + condition_or_lab."""
        commitment = {
            "id": "cmt_lab",
            "label": "ferritin blood test",
            "expected_evidence": "lab_value",
            "scheduled_from": "2026-06-18",
            "created_at": "2026-06-18T11:00:00Z",
        }
        # Display string "Jul 14" > "2026-06-18" lexicographically, but ISO created_at is BEFORE since -> False!
        state_before = {
            "visits": [],
            "memories": [{
                "id": "m1",
                "category": "condition_or_lab",
                "fact": "Old ferritin 14 ng/mL",
                "noted_date": "Jul 14",
                "created_at": "2026-05-01T09:00:00Z",
            }],
        }
        self.assertFalse(agent._evidence_exists(state_before, commitment))

        # New condition_or_lab memory AFTER since -> True!
        state_after_col = {
            "visits": [],
            "memories": [{
                "id": "m2",
                "category": "condition_or_lab",
                "fact": "Updated ferritin 38 ng/mL",
                "noted_date": "Aug 02",
                "created_at": "2026-08-02T09:00:00Z",
            }],
        }
        self.assertTrue(agent._evidence_exists(state_after_col, commitment))

        # New lab memory AFTER since -> True!
        state_after_lab = {
            "visits": [],
            "memories": [{
                "id": "m3",
                "category": "lab",
                "fact": "Ferritin 40 ng/mL",
                "noted_date": "Aug 05",
                "created_at": "2026-08-05T09:00:00Z",
            }],
        }
        self.assertTrue(agent._evidence_exists(state_after_lab, commitment))

        # memory_update also uses ISO dates rather than noted_date
        mem_cmt = {
            "id": "cmt_mem",
            "label": "iron",
            "expected_evidence": "memory_update",
            "scheduled_from": "2026-06-18",
            "created_at": "2026-06-18T11:00:00Z",
        }
        self.assertFalse(agent._evidence_exists(
            {"memories": [{"fact": "Stopped iron", "noted_date": "Jul 14", "created_at": "2026-05-10T09:00:00Z"}]},
            mem_cmt,
        ))
        self.assertTrue(agent._evidence_exists(
            {"memories": [{"fact": "Restarted iron bisglycinate", "noted_date": "Aug 01", "created_at": "2026-08-01T09:00:00Z"}]},
            mem_cmt,
        ))

    def test_parse_interval_french_and_english(self):
        """parse_interval parses French and English number words and units, leaving vague text None."""
        cases = {
            "in six weeks": timedelta(days=42),
            "in 2 months": timedelta(days=60),
            "in a fortnight": timedelta(days=14),
            "dans six semaines": timedelta(days=42),
            "dans trois mois": timedelta(days=90),
            "dans un mois": timedelta(days=30),
            "dans une semaine": timedelta(days=7),
            "dans douze jours": timedelta(days=12),
            "dans deux ans": timedelta(days=730),
            "dans une année": timedelta(days=365),
            "dans quatre années": timedelta(days=4 * 365),
            "dans 10 jours": timedelta(days=10),
            "dans un an": timedelta(days=365),
            "après l'été": None,
            "periodically": None,
            "": None,
        }
        for raw, expected in cases.items():
            self.assertEqual(agent.parse_interval(raw), expected, msg=f"Failed for {raw!r}")

    def test_pending_confirmations_scoped_across_two_visits(self):
        """Visit 2 does not inherit Visit 1's unresolved pending confirmations or proposed quantities."""
        # Visit 1 proposes amlodipine 5 mg and leaves it pending
        fake_v1 = FakeGeminiClient([
            _fake_interaction([
                _function_call_step(
                    "fc_p1",
                    "propose_clinical_fact",
                    {
                        "kind": "medication",
                        "proposed_text": "amlodipine 5 mg once daily",
                        "transcript_quote": "start amlodipine 5 mg once daily",
                        "status_in_visit": "prescribed",
                    },
                ),
                _function_call_step(
                    "fc_s1",
                    "record_visit_summary",
                    {
                        "title": "Visit 1: blood pressure check",
                        "summary": "Started amlodipine 5 mg once daily.",
                        "key_findings": ["BP elevated"],
                        "plan_and_medications": ["amlodipine 5 mg once daily"],
                        "follow_ups": ["Recheck BP"],
                    },
                ),
            ]),
            _fake_interaction([_text_step("Saved visit 1.")]),
        ])
        with patch.object(agent, "_get_client", return_value=fake_v1):
            out1 = agent.summarize_doctor_visit(
                transcript="Doctor: Let's start amlodipine 5 mg once daily and recheck BP.",
                appointment_date="2027-01-10",
                doctor_name="Dr. Bernard",
            )
        v1 = out1["visit"]
        self.assertEqual(len(v1["pending_confirmation_ids"]), 1)
        self.assertEqual(v1["unsourced_quantities"], [])
        p1_id = v1["pending_confirmation_ids"][0]

        # Visit 2 proposes metformin 500 mg, while summary mentions an unsourced 5 mg from Visit 1
        fake_v2 = FakeGeminiClient([
            _fake_interaction([
                _function_call_step(
                    "fc_p2",
                    "propose_clinical_fact",
                    {
                        "kind": "medication",
                        "proposed_text": "metformin 500 mg",
                        "transcript_quote": "try metformin 500 mg with dinner",
                        "status_in_visit": "prescribed",
                    },
                ),
                _function_call_step(
                    "fc_s2",
                    "record_visit_summary",
                    {
                        "title": "Visit 2: follow-up",
                        "summary": "Added metformin 500 mg and noted 5 mg dose.",
                        "key_findings": [],
                        "plan_and_medications": ["metformin 500 mg"],
                        "follow_ups": [],
                    },
                ),
            ]),
            _fake_interaction([_text_step("Saved visit 2.")]),
        ])
        with patch.object(agent, "_get_client", return_value=fake_v2):
            out2 = agent.summarize_doctor_visit(
                transcript="Doctor: Let's try metformin 500 mg with dinner.",
                appointment_date="2027-01-20",
                doctor_name="Dr. Picard",
            )
        v2 = out2["visit"]
        self.assertEqual(len(v2["pending_confirmation_ids"]), 1)
        self.assertNotIn(p1_id, v2["pending_confirmation_ids"])
        # 5 mg was NOT proposed in Visit 2, so it MUST be flagged as unsourced
        self.assertIn("5 mg", v2["unsourced_quantities"])
        self.assertNotIn("500 mg", v2["unsourced_quantities"])
        # Verify visit_id stamps on pending confirmations
        st = out2["state"]
        p_map = {p["id"]: p for p in st["pending_confirmations"]}
        self.assertEqual(p_map[p1_id]["visit_id"], v1["id"])
        self.assertEqual(p_map[v2["pending_confirmation_ids"][0]]["visit_id"], v2["id"])

    def test_delete_my_copy_removes_all_linked_memories_pending_and_commitments(self):
        """Rule A10: delete_my_copy deletes visit, saved memories, confirmed memories, pending items, and commitments."""
        initial_mem_ids = {m["id"] for m in agent.load_state()["memories"]}

        fake = FakeGeminiClient([
            _fake_interaction([
                _function_call_step(
                    "fc_save",
                    "save_memory",
                    {
                        "fact": "Doctor noted tender lower right back",
                        "category": "symptom_pattern",
                        "salience": "high",
                        "is_temporary": False,
                    },
                ),
                _function_call_step(
                    "fc_p1",
                    "propose_clinical_fact",
                    {
                        "kind": "medication",
                        "proposed_text": "naproxen 250 mg",
                        "transcript_quote": "take naproxen 250 mg",
                        "status_in_visit": "prescribed",
                    },
                ),
                _function_call_step(
                    "fc_p2",
                    "propose_clinical_fact",
                    {
                        "kind": "lab_order",
                        "proposed_text": "CBC and ferritin panel",
                        "transcript_quote": "order a CBC and ferritin panel",
                        "status_in_visit": "prescribed",
                    },
                ),
                _function_call_step(
                    "fc_cmt",
                    "record_commitment",
                    {
                        "label": "follow-up visit",
                        "interval_text": "dans trois semaines",
                        "expected_evidence": "visit",
                        "transcript_quote": "on se revoit dans trois semaines",
                    },
                ),
                _function_call_step(
                    "fc_sum",
                    "record_visit_summary",
                    {
                        "title": "Back pain consult",
                        "summary": "Examined lower right back and ordered labs.",
                        "key_findings": ["Tender lower right back"],
                        "plan_and_medications": ["naproxen 250 mg", "CBC and ferritin panel"],
                        "follow_ups": ["Follow-up in three weeks"],
                    },
                ),
            ]),
            _fake_interaction([_text_step("Visit saved.")]),
        ])
        with patch.object(agent, "_get_client", return_value=fake):
            out = agent.summarize_doctor_visit(
                transcript="Doctor: Take naproxen 250 mg, order a CBC and ferritin panel, on se revoit dans trois semaines.",
                appointment_date="2027-01-13",
                doctor_name="Dr. Lucas Picard",
            )

        visit_id = out["visit"]["id"]
        pending_ids = out["visit"]["pending_confirmation_ids"]
        self.assertEqual(len(pending_ids), 2)
        self.assertEqual(len(out["visit"]["scheduled_commitment_ids"]), 1)

        # Confirm one pending item -> creates a new memory that must inherit visit_id
        st_confirmed = agent.resolve_confirmation(pending_ids[0], "confirm")
        confirmed_item = next(p for p in st_confirmed["pending_confirmations"] if p["id"] == pending_ids[0])
        confirmed_mem = next(m for m in st_confirmed["memories"] if m["id"] == confirmed_item["memory_id"])
        self.assertEqual(confirmed_mem.get("visit_id"), visit_id)

        # Delete my copy -> everything tied to visit_id vanishes; prior Camille memories stay intact
        deleted = agent.delete_my_copy(visit_id)
        st_after = deleted["state"]
        self.assertFalse(any(v["id"] == visit_id for v in st_after["visits"]))
        self.assertFalse(any(m.get("visit_id") == visit_id for m in st_after["memories"]))
        self.assertFalse(any(p.get("visit_id") == visit_id for p in st_after["pending_confirmations"]))
        self.assertFalse(any(c.get("visit_id") == visit_id for c in st_after["commitments"]))
        self.assertTrue(initial_mem_ids.issubset({m["id"] for m in st_after["memories"]}))

    def test_followup_points_and_uncovered_points_reach_payloads_and_close_during(self):
        """followup_points & uncovered_points persist on visit, enter doctor payload, and close active During visit."""
        # Start an active Guided During visit first
        during.begin(use_demo_brief=True, lang="en-US")
        self.assertEqual(during.get_visit()["state"], "LOAD_CHECKLIST")

        fake = FakeGeminiClient([
            _fake_interaction([
                _function_call_step(
                    "fc_sum",
                    "record_visit_summary",
                    {
                        "title": "Oncology consult",
                        "summary": "Reviewed symptoms and ordered imaging.",
                        "key_findings": ["Back pain worsening"],
                        "plan_and_medications": ["Chest CT ordered"],
                        "follow_ups": ["Review CT results"],
                    },
                )
            ]),
            _fake_interaction([_text_step("Saved your visit.")]),
        ])
        with patch.object(agent, "_get_client", return_value=fake):
            out = agent.summarize_doctor_visit(
                transcript="Doctor: Let's order a chest CT and review the results together.",
                appointment_date="2027-01-13",
                doctor_name="Dr. Lucas Picard",
                specialty="Oncologist",
                followup_points=["Forgot to mention occasional night sweats"],
                uncovered_points=["Whether symptoms could be linked to work"],
            )

        visit = out["visit"]
        st = out["state"]
        self.assertEqual(visit["followup_points"], ["Forgot to mention occasional night sweats"])
        self.assertEqual(visit["uncovered_points"], ["Whether symptoms could be linked to work"])
        self.assertEqual(st["during"]["state"], "HANDOFF_AFTER")

        payload = agent.build_followup_payloads(st, visit)
        self.assertEqual(payload["doctor"]["patient_added_points"], ["Forgot to mention occasional night sweats"])
        self.assertEqual(payload["doctor"]["uncovered_from_checklist"], ["Whether symptoms could be linked to work"])

        # Also verify draft_followup_emails uses Gemini Interactions API cleanly
        draft_json = json.dumps({
            "patient": {"subject": "After your consult", "body": "Chest CT ordered."},
            "doctor": {"subject": "Follow-up points", "body": "Patient added: occasional night sweats."},
        })
        fake_draft = FakeGeminiClient([_fake_interaction([_text_step(draft_json)])])
        with patch.object(agent, "_get_client", return_value=fake_draft):
            drafted = agent.draft_followup_emails(visit["id"])
        self.assertEqual(drafted["drafts"]["doctor"]["subject"], "Follow-up points")
        self.assertEqual(drafted["payload"]["doctor"]["patient_added_points"], ["Forgot to mention occasional night sweats"])

    def test_api_during_lang_updates_visit_language(self):
        """POST /api/during/lang calls during.set_lang and persists updated visit."""
        during.begin(use_demo_brief=True, lang="en-US")
        res = app_module.api_during_lang(app_module.DuringLangRequest(lang="fr-FR"))
        self.assertEqual(res["visit"]["lang"], "fr-FR")
        self.assertEqual(during.get_visit()["lang"], "fr-FR")

    def test_transcribe_audio_strips_codecs_and_calls_v1beta(self):
        """transcribe_audio strips codec suffix, maps Safari mp4->m4a, passes v1beta & language_codes, tracks tokens."""
        before_in = agent.load_state()["totals"]["input_tokens"]
        fake = FakeGeminiClient([
            _fake_interaction(
                [_text_step("  J'ai mal dans le bas du dos depuis juillet.  ")],
                in_tok=80,
                out_tok=18,
            ),
            _fake_interaction([_text_step("Back pain is worse at night.")], in_tok=0, out_tok=0),
        ])
        with patch.object(agent, "_get_client", return_value=fake):
            out_fr = agent.transcribe_audio(
                audio_base64="data:audio/webm;base64,UklGRg==",
                mime_type="audio/webm;codecs=opus",
                lang="fr-FR",
            )
            out_m4a = agent.transcribe_audio(
                audio_base64="UklGRg==",
                mime_type="audio/mp4;codecs=mp4a.40.2",
                lang="en",
            )

        self.assertEqual(out_fr["text"], "J'ai mal dans le bas du dos depuis juillet.")
        self.assertEqual(out_fr["model"], agent.TRANSCRIBE_MODEL)
        self.assertIsInstance(out_fr["latency_ms"], int)

        call1 = fake.calls[0]
        self.assertEqual(call1["model"], "gemini-3.5-transcribe")
        self.assertEqual(call1["api_version"], "v1beta")
        self.assertIs(call1["store"], False)
        self.assertEqual(call1["input"], [{"type": "audio", "data": "UklGRg==", "mime_type": "audio/webm"}])
        self.assertEqual(call1["generation_config"], {"transcription_config": {"language_codes": ["fr-FR"]}})

        call2 = fake.calls[1]
        self.assertEqual(call2["input"][0]["mime_type"], "audio/m4a")
        self.assertEqual(call2["generation_config"], {"transcription_config": {"language_codes": ["en-US"]}})
        self.assertEqual(out_m4a["text"], "Back pain is worse at night.")

        # Token usage accumulated safely
        self.assertEqual(agent.load_state()["totals"]["input_tokens"], before_in + 80)

    def test_transcribe_audio_empty_and_post_api_transcribe_route(self):
        """Empty audio returns empty text without calling API; POST /api/transcribe returns transcript & handles errors."""
        # Empty audio short-circuits cleanly without calling _get_client
        with patch.object(agent, "_get_client", side_effect=AssertionError("should not call API")):
            empty = agent.transcribe_audio("   ", mime_type="audio/webm", lang="en-US")
        self.assertEqual(empty, {"text": "", "model": agent.TRANSCRIBE_MODEL, "latency_ms": 0})

        client = TestClient(app_module.app)
        fake = FakeGeminiClient([_fake_interaction([_text_step("Take ibuprofen if needed.")])])
        with patch.object(agent, "_get_client", return_value=fake):
            resp = client.post(
                "/api/transcribe",
                json={"audio_base64": "UklGRg==", "mime_type": "audio/webm;codecs=opus", "lang": "en-US"},
                headers={"X-Session-Id": "sess_tr_1"},
            )
        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertEqual(body["text"], "Take ibuprofen if needed.")
        self.assertEqual(body["model"], "gemini-3.5-transcribe")

        # Missing API key returns 500 with clear error message
        with patch.object(agent, "_get_client", side_effect=RuntimeError("Missing GEMINI_API_KEY in environment.")):
            err_resp = client.post(
                "/api/transcribe",
                json={"audio_base64": "UklGRg==", "mime_type": "audio/webm", "lang": "en-US"},
                headers={"X-Session-Id": "sess_tr_1"},
            )
        self.assertEqual(err_resp.status_code, 500)
        self.assertIn("Missing GEMINI_API_KEY", err_resp.json()["detail"])

    def test_build_live_transcribe_config_and_missing_key(self):
        """build_live_transcribe_config sets TEXT modality, VERBATIM mode, and normalized language_codes."""
        cfg_en = agent.build_live_transcribe_config("en-US")
        self.assertEqual(cfg_en.response_modalities, ["TEXT"])
        self.assertEqual(cfg_en.input_audio_transcription.language_codes, ["en-US"])
        self.assertEqual(cfg_en.input_audio_transcription.mode, "VERBATIM")

        cfg_fr = agent.build_live_transcribe_config("fr")
        self.assertEqual(cfg_fr.input_audio_transcription.language_codes, ["fr-FR"])

        cfg_auto = agent.build_live_transcribe_config("")
        self.assertEqual(cfg_auto.input_audio_transcription.language_codes, [])

        with patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(RuntimeError) as ctx:
                agent.get_live_client()
            self.assertIn("Missing GEMINI_API_KEY", str(ctx.exception))

    def test_ws_transcribe_streams_pcm_interim_final_flush_stop_multi_turn(self):
        """WS /ws/transcribe forwards PCM + flush/stop and relays interim + final across multiple turns."""
        sent_inputs = []
        connect_calls = []

        class FakeLiveSession:
            def __init__(self):
                self._turn_idx = 0
                self._queue = asyncio.Queue()

            async def send_realtime_input(self, **kwargs):
                sent_inputs.append(kwargs)
                if kwargs.get("audio") is not None:
                    if len([x for x in sent_inputs if x.get("audio") is not None]) == 1:
                        await self._queue.put(SimpleNamespace(
                            server_content=SimpleNamespace(
                                interim_input_transcription=SimpleNamespace(text="J'ai mal"),
                                input_transcription=None,
                                turn_complete=False,
                                generation_complete=False,
                            )
                        ))
                    else:
                        await self._queue.put(SimpleNamespace(
                            server_content=SimpleNamespace(
                                interim_input_transcription=SimpleNamespace(text="Depuis"),
                                input_transcription=None,
                                turn_complete=False,
                                generation_complete=False,
                            )
                        ))
                elif kwargs.get("audio_stream_end"):
                    self._turn_idx += 1
                    if self._turn_idx == 1:
                        await self._queue.put(SimpleNamespace(
                            server_content=SimpleNamespace(
                                interim_input_transcription=None,
                                input_transcription=SimpleNamespace(text="J'ai mal au dos."),
                                turn_complete=True,
                                generation_complete=True,
                            )
                        ))
                        await self._queue.put(None)  # End turn 1 iterator so loop re-enters session.receive()
                    else:
                        await self._queue.put(SimpleNamespace(
                            server_content=SimpleNamespace(
                                interim_input_transcription=None,
                                input_transcription=SimpleNamespace(text="Depuis juillet."),
                                turn_complete=True,
                                generation_complete=True,
                            )
                        ))
                        await self._queue.put(None)

            async def receive(self):
                while True:
                    item = await self._queue.get()
                    if item is None:
                        return
                    yield item

        class FakeLiveCtx:
            def __init__(self, session):
                self._session = session

            async def __aenter__(self):
                return self._session

            async def __aexit__(self, exc_type, exc, tb):
                return False

        fake_session = FakeLiveSession()

        def fake_connect(*, model, config):
            connect_calls.append({"model": model, "config": config})
            return FakeLiveCtx(fake_session)

        fake_client = SimpleNamespace(aio=SimpleNamespace(live=SimpleNamespace(connect=fake_connect)))

        client = TestClient(app_module.app)
        with patch.object(app_module, "get_live_client", return_value=fake_client):
            with client.websocket_connect("/ws/transcribe?lang=fr") as ws:
                ready = ws.receive_json()
                self.assertEqual(
                    ready,
                    {
                        "type": "ready",
                        "model": agent.LIVE_TRANSCRIBE_MODEL,
                        "max_seconds": 180,
                        "idle_seconds": 45,
                    },
                )

                # Turn 1: stream PCM -> interim -> flush -> final
                ws.send_bytes(b"\x01\x02" * 160)
                self.assertEqual(ws.receive_json(), {"type": "interim", "text": "J'ai mal"})
                ws.send_json({"type": "flush"})
                self.assertEqual(ws.receive_json(), {"type": "final", "text": "J'ai mal au dos."})

                # Turn 2: stream PCM -> interim -> stop -> trailing final
                ws.send_bytes(b"\x03\x04" * 160)
                self.assertEqual(ws.receive_json(), {"type": "interim", "text": "Depuis"})
                ws.send_json({"type": "stop"})
                self.assertEqual(ws.receive_json(), {"type": "final", "text": "Depuis juillet."})

        self.assertEqual(len(connect_calls), 1)
        self.assertEqual(connect_calls[0]["model"], agent.LIVE_TRANSCRIBE_MODEL)
        self.assertEqual(connect_calls[0]["config"].input_audio_transcription.language_codes, ["fr-FR"])
        audio_calls = [c["audio"] for c in sent_inputs if c.get("audio") is not None]
        self.assertEqual(len(audio_calls), 2)
        self.assertEqual(audio_calls[0].mime_type, "audio/pcm;rate=16000")
        self.assertEqual(audio_calls[0].data, b"\x01\x02" * 160)
        end_calls = [c for c in sent_inputs if c.get("audio_stream_end") is True]
        self.assertEqual(len(end_calls), 2)

    def test_ws_transcribe_missing_key_emits_error_frame(self):
        """WS /ws/transcribe sends a structured JSON error frame when GEMINI_API_KEY is missing."""
        client = TestClient(app_module.app)
        with patch.object(
            app_module,
            "get_live_client",
            side_effect=RuntimeError("Missing GEMINI_API_KEY in environment."),
        ):
            with client.websocket_connect("/ws/transcribe?lang=en-US") as ws:
                err = ws.receive_json()
                self.assertEqual(err["type"], "error")
                self.assertIn("Missing GEMINI_API_KEY", err["message"])

    def test_ws_transcribe_idle_timeout_flushes_and_closes(self):
        """WS /ws/transcribe enforces idle timeout, flushes Gemini, sends timeout frame, and closes cleanly."""
        sent_inputs = []
        session_closed = {"closed": False}

        class SilentLiveSession:
            def __init__(self):
                self._queue = asyncio.Queue()

            async def send_realtime_input(self, **kwargs):
                sent_inputs.append(kwargs)
                if kwargs.get("audio_stream_end"):
                    await self._queue.put(SimpleNamespace(
                        server_content=SimpleNamespace(
                            interim_input_transcription=None,
                            input_transcription=None,
                            turn_complete=True,
                            generation_complete=True,
                        )
                    ))

            async def receive(self):
                while True:
                    yield await self._queue.get()

        class FakeCtx:
            def __init__(self):
                self._s = SilentLiveSession()

            async def __aenter__(self):
                return self._s

            async def __aexit__(self, exc_type, exc, tb):
                session_closed["closed"] = True
                return False

        fake_client = SimpleNamespace(aio=SimpleNamespace(live=SimpleNamespace(connect=lambda **kw: FakeCtx())))
        client = TestClient(app_module.app)
        with (
            patch.object(app_module, "get_live_client", return_value=fake_client),
            patch.object(app_module, "LIVE_IDLE_SECONDS", 0.12),
            patch.object(app_module, "LIVE_MAX_SECONDS", 5.0),
        ):
            with client.websocket_connect("/ws/transcribe?lang=en-US") as ws:
                ready = ws.receive_json()
                self.assertEqual(ready["type"], "ready")
                self.assertEqual(ready["idle_seconds"], 0.12)
                self.assertEqual(ready["max_seconds"], 5)

                timeout_ev = ws.receive_json()
                self.assertEqual(timeout_ev["type"], "timeout")
                self.assertEqual(timeout_ev["reason"], "idle")
                self.assertIn("silence", timeout_ev["message"].lower())

        self.assertTrue(any(c.get("audio_stream_end") is True for c in sent_inputs))
        self.assertTrue(session_closed["closed"])

    def test_ws_transcribe_max_duration_timeout_flushes_trailing_final_and_closes(self):
        """WS /ws/transcribe enforces max_duration even during active speech, drains final, and closes."""
        sent_inputs = []
        session_closed = {"closed": False}

        class ActiveLiveSession:
            def __init__(self):
                self._queue = asyncio.Queue()

            async def send_realtime_input(self, **kwargs):
                sent_inputs.append(kwargs)
                if kwargs.get("audio") is not None:
                    await self._queue.put(SimpleNamespace(
                        server_content=SimpleNamespace(
                            interim_input_transcription=SimpleNamespace(text="Still speaking"),
                            input_transcription=None,
                            turn_complete=False,
                            generation_complete=False,
                        )
                    ))
                elif kwargs.get("audio_stream_end"):
                    await self._queue.put(SimpleNamespace(
                        server_content=SimpleNamespace(
                            interim_input_transcription=None,
                            input_transcription=SimpleNamespace(text="Still speaking right before cap."),
                            turn_complete=True,
                            generation_complete=True,
                        )
                    ))

            async def receive(self):
                while True:
                    yield await self._queue.get()

        class FakeCtx:
            def __init__(self):
                self._s = ActiveLiveSession()

            async def __aenter__(self):
                return self._s

            async def __aexit__(self, exc_type, exc, tb):
                session_closed["closed"] = True
                return False

        fake_client = SimpleNamespace(aio=SimpleNamespace(live=SimpleNamespace(connect=lambda **kw: FakeCtx())))
        client = TestClient(app_module.app)
        with (
            patch.object(app_module, "get_live_client", return_value=fake_client),
            patch.object(app_module, "LIVE_MAX_SECONDS", 0.16),
            patch.object(app_module, "LIVE_IDLE_SECONDS", 5.0),
        ):
            with client.websocket_connect("/ws/transcribe?lang=en-US") as ws:
                ready = ws.receive_json()
                self.assertEqual(ready["type"], "ready")
                self.assertEqual(ready["max_seconds"], 0.16)

                ws.send_bytes(b"\x01\x02" * 160)
                interim = ws.receive_json()
                self.assertEqual(interim, {"type": "interim", "text": "Still speaking"})

                trailing_final = ws.receive_json()
                self.assertEqual(trailing_final, {"type": "final", "text": "Still speaking right before cap."})

                timeout_ev = ws.receive_json()
                self.assertEqual(timeout_ev["type"], "timeout")
                self.assertEqual(timeout_ev["reason"], "max_duration")
                self.assertIn("auto-paused", timeout_ev["message"].lower())

        self.assertTrue(any(c.get("audio_stream_end") is True for c in sent_inputs))
        self.assertTrue(session_closed["closed"])

    def test_ws_transcribe_french_idle_timeout_message(self):
        """WS /ws/transcribe?lang=fr-FR emits French timeout message on silence."""
        class SilentLiveSession:
            def __init__(self):
                self._queue = asyncio.Queue()

            async def send_realtime_input(self, **kwargs):
                if kwargs.get("audio_stream_end"):
                    await self._queue.put(SimpleNamespace(
                        server_content=SimpleNamespace(
                            interim_input_transcription=None,
                            input_transcription=None,
                            turn_complete=True,
                            generation_complete=True,
                        )
                    ))

            async def receive(self):
                while True:
                    yield await self._queue.get()

        class FakeCtx:
            async def __aenter__(self):
                return SilentLiveSession()

            async def __aexit__(self, exc_type, exc, tb):
                return False

        fake_client = SimpleNamespace(aio=SimpleNamespace(live=SimpleNamespace(connect=lambda **kw: FakeCtx())))
        client = TestClient(app_module.app)
        with (
            patch.object(app_module, "get_live_client", return_value=fake_client),
            patch.object(app_module, "LIVE_IDLE_SECONDS", 0.12),
            patch.object(app_module, "LIVE_MAX_SECONDS", 5.0),
        ):
            with client.websocket_connect("/ws/transcribe?lang=fr-FR") as ws:
                ready = ws.receive_json()
                self.assertEqual(ready["type"], "ready")
                timeout_ev = ws.receive_json()
                self.assertEqual(timeout_ev["type"], "timeout")
                self.assertEqual(timeout_ev["reason"], "idle")
                self.assertIn("Micro mis en pause", timeout_ev["message"])
                self.assertIn("Reprendre", timeout_ev["message"])


if __name__ == "__main__":
    unittest.main()
