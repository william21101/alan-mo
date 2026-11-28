"""Seed a longitudinal history for the demo persona, Camille Martin.

Run once against a stopped server, then start the app:

    python3 seed_camille.py
    .venv/bin/uvicorn app:app --reload --host 127.0.0.1 --port 8000

Overwrites state.json. Everything here is fictional demo data for a product
demo, built to exercise the rules rather than to be clinically exhaustive:
one episode still open with unfilled slots, one taken over by the oncologist,
memories that have evolved and one that has resolved, a dated commitment and
an undated one, and a dose held for confirmation that was misheard.
"""
from datetime import datetime, timezone

import agent
from agent import _make_session, save_state


def iso(day: str) -> str:
    return f"{day}T09:00:00Z"


S = [
    ("Jan 12", "sess_1"),
    ("Feb 04", "sess_2"),
    ("Mar 18", "sess_3"),
    ("Apr 02", "sess_4"),
    ("Jun 15", "sess_5"),
]

state = {
    "sessions": [
        {**_make_session(i + 1, label), "id": sid, "created_at": iso("2026-01-01")}
        for i, (label, sid) in enumerate(S)
    ],
    "active_session_id": "sess_5",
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
    "totals": {"turns": 14, "input_tokens": 48210, "output_tokens": 9840},
}


def mem(fact, category, salience, noted, sid, *, temporary=False, status="active", history=None):
    mid = f"mem_{state['next_memory_num']}"
    state["next_memory_num"] += 1
    state["memories"].append({
        "id": mid, "fact": fact, "category": category, "salience": salience,
        "is_temporary": temporary, "status": status, "noted_date": noted,
        "source_session": sid, "created_at": iso("2026-01-12"),
        "last_updated_at": iso("2026-06-15"), "history": history or [],
    })
    return mid


# --- Who she is ----------------------------------------------------------
mem("58 years old, secondary school teacher in Lyon", "profile", "medium", "Jan 12", "sess_1")
mem("Former smoker, stopped 2019, about 20 pack-years", "lifestyle", "high", "Jan 12", "sess_1")
mem("Lives with her partner Helene; daughter at university in Nantes", "profile", "low", "Jan 12", "sess_1")
mem("Prefers short, plain answers", "preference", "medium", "Jan 12", "sess_1")

# --- Her care team -------------------------------------------------------
mem("Followed at Centre Leon Berard under Dr Lucas Picard, oncologist", "profile", "high", "Mar 18", "sess_3")
mem("Medecin traitant is Dr Amine Berrada in Villeurbanne", "profile", "high", "Mar 18", "sess_3")
mem("Bloods drawn at home by an infirmiere liberale", "preference", "medium", "Apr 02", "sess_4")
mem("ALD 30 exemption granted April 2026", "profile", "medium", "Apr 02", "sess_4")

# --- The arc of the illness ---------------------------------------------
mem("Dry cough since December 2025, worse lying down", "symptom_pattern", "high", "Jan 12", "sess_1")
mem("4 kg unintentional weight loss and exertional dyspnoea, Jan to Feb 2026", "symptom_pattern", "high", "Feb 04", "sess_2")
mem("CT 14 Feb 2026: 3.2 cm right upper lobe mass with ipsilateral mediastinal nodes", "condition_or_lab", "high", "Feb 04", "sess_2")
mem("PET and EBUS-TBNA late Feb 2026; RCP 11 Mar 2026", "condition_or_lab", "medium", "Mar 18", "sess_3")
mem("Unresectable stage IIIA lung adenocarcinoma (T2aN2M0), diagnosed 18 Mar 2026", "condition_or_lab", "high", "Mar 18", "sess_3")
mem("EGFR exon 19 deletion; PD-L1 15%", "condition_or_lab", "high", "Mar 18", "sess_3")

# --- Treatment -----------------------------------------------------------
mem("Definitive concurrent chemoradiotherapy April to May 2026: cisplatin-vinorelbine with 60 Gy in 30 fractions",
    "medication", "high", "Mar 18", "sess_3")
mem("Consolidation osimertinib 80 mg once daily from 10 Jun 2026, per LAURA", "medication", "high", "Jun 15", "sess_5")

# --- On treatment --------------------------------------------------------
mem("Grade 1 acneiform rash since starting treatment", "symptom_pattern", "medium", "Apr 02", "sess_4")
mem("Intermittent loose stools, manageable without medication", "symptom_pattern", "medium", "Apr 02", "sess_4")
mem("Radiation oesophagitis during May 2026, settled after radiotherapy ended", "acute_episode", "medium", "Jun 15", "sess_5",
    temporary=True, status="resolved",
    history=[{"at": iso("2026-06-15"), "note": "resolved: settled once radiotherapy finished"}])
mem("Fatigue led her to drop to four teaching days a week", "lifestyle", "medium", "Jun 15", "sess_5")
mem("Monitoring on osimertinib: FBC, LFTs, creatinine, and ECG for QTc at baseline and periodically",
    "condition_or_lab", "high", "Jun 15", "sess_5")

# --- Episodes: one open with gaps, one the oncologist has taken over ------
state["episodes"] = [
    {
        "id": "ep_cough", "label": "cough", "status": "under_care",
        "slots": {
            "onset": {"member_said": "since just before Christmas", "session_date": "Jan 12", "recorded_at": iso("2026-01-12")},
            "time_course": {"member_said": "every day, worse when I lie down", "session_date": "Jan 12", "recorded_at": iso("2026-01-12")},
            "site": {"member_said": "deep in my chest on the right", "session_date": "Feb 04", "recorded_at": iso("2026-02-04")},
            "severity": {"member_said": "it wakes me most nights", "session_date": "Feb 04", "recorded_at": iso("2026-02-04")},
            "character": {"member_said": "dry, nothing comes up", "session_date": "Mar 18", "recorded_at": iso("2026-03-18")},
            "associated": {"member_said": "losing weight, and short of breath on the stairs", "session_date": "Mar 18", "recorded_at": iso("2026-03-18")},
            "prior": {"member_said": "never anything like this", "session_date": "Mar 18", "recorded_at": iso("2026-03-18")},
            "modifiers": {"member_said": "sitting up helps a bit", "session_date": "Mar 18", "recorded_at": iso("2026-03-18")},
        },
        "opened_session": "Jan 12", "under_care_since": "2026-03-18",
        "created_at": iso("2026-01-12"), "updated_at": iso("2026-03-18"),
    },
    {
        # Still open, deliberately incomplete: this is what Mo asks about next.
        "id": "ep_ankle", "label": "ankle swelling", "status": "open",
        "slots": {
            "onset": {"member_said": "I noticed it about ten days ago", "session_date": "Jun 15", "recorded_at": iso("2026-06-15")},
            "time_course": {"member_said": "worse by the evening, better in the morning", "session_date": "Jun 15", "recorded_at": iso("2026-06-15")},
        },
        "opened_session": "Jun 15",
        "created_at": iso("2026-06-15"), "updated_at": iso("2026-06-15"),
    },
]

# --- Commitments: one dated, one deliberately unparseable ----------------
state["commitments"] = [
    {
        "id": "cm_1", "label": "bloods before next cycle", "interval_text": "in four weeks",
        "expected_evidence": "lab_value", "transcript_quote": "bloods again in four weeks before we go on",
        "due_date": "2026-04-15", "scheduled_from": "2026-03-18", "status": "scheduled",
        "surfaced_count": 0, "session_date": "Mar 18", "created_at": iso("2026-03-18"),
    },
    {
        # "periodically" does not parse, and is left undated rather than guessed.
        "id": "cm_2", "label": "FBC, LFTs, creatinine and ECG for QTc", "interval_text": "at baseline and periodically",
        "expected_evidence": "lab_value", "transcript_quote": "we'll check bloods and an ECG at baseline and periodically",
        "due_date": None, "scheduled_from": "2026-06-10", "status": "scheduled",
        "surfaced_count": 0, "session_date": "Jun 15", "created_at": iso("2026-06-15"),
    },
]

# --- A dose held for confirmation, misheard by the transcriber -----------
state["pending_confirmations"] = [{
    "id": "pc_1", "kind": "dose",
    "proposed_text": "osimertinib 18 mg once daily",
    "transcript_quote": "we'll start you on osimertinib, eighty milligrams, one tablet a day",
    "status_in_visit": "prescribed", "route": "pending", "status": "pending",
    "final_text": "osimertinib 18 mg once daily", "corrected_by_member": False,
    "session_date": "Mar 18", "created_at": iso("2026-03-18"),
}]

state["skipped_memories"] = [
    {"id": "sk_1", "snippet": "Talked about her daughter's exam results", "reason": "personal news, not health-relevant",
     "session_date": "Feb 04", "source_session": "sess_2", "created_at": iso("2026-02-04")},
    {"id": "sk_2", "snippet": "Read that turmeric shrinks tumours", "reason": "unverified claim from the internet, not a clinical fact about her",
     "session_date": "Apr 02", "source_session": "sess_4", "created_at": iso("2026-04-02")},
    {"id": "sk_3", "snippet": "Doctor and patient discussed the weather and parking",
     "reason": "small talk during the appointment", "session_date": "Mar 18", "source_session": "sess_3", "created_at": iso("2026-03-18")},
]

state["visits"] = [{
    "id": "visit_1", "appointment_date": "2026-03-18", "date_display": "18 Mar",
    "doctor_name": "Dr Lucas Picard", "specialty": "Oncology",
    "title": "Diagnosis and start of targeted treatment",
    "summary": ("Dr Picard explained the biopsy and molecular results, confirmed a stage IIIA adenocarcinoma "
                "of the right upper lobe with an EGFR exon 19 deletion, and started a daily targeted tablet. "
                "Blood tests were arranged before the next cycle and a repeat scan was discussed."),
    "key_findings": ["Stage IIIA adenocarcinoma, right upper lobe", "EGFR exon 19 deletion"],
    "plan_and_medications": ["Start daily targeted therapy", "Bloods before the next cycle"],
    "follow_ups": ["Blood test in four weeks", "Repeat CT after the summer"],
    "transcript": ("Dr Picard: The biopsy confirms an adenocarcinoma, and the molecular testing found an EGFR mutation.\n"
                   "Camille: Is that bad?\n"
                   "Dr Picard: It means there is a tablet that targets it directly. We'll start you on osimertinib, "
                   "eighty milligrams, one tablet a day.\n"
                   "Camille: Any side effects?\n"
                   "Dr Picard: A rash and loose stools are common. If the rash is bad we could add a topical antibiotic, "
                   "but let's see how you go.\n"
                   "Dr Picard: Bloods again in four weeks before we go on, and we'll rescan you after the summer holidays.\n"
                   "Camille: Parking here is impossible.\n"
                   "Dr Picard: It always is. See you in four weeks."),
    "saved_memory_ids": ["mem_8", "mem_9"], "updated_memory_ids": [], "skipped_count": 1,
    "pending_confirmation_ids": ["pc_1"], "scheduled_commitment_ids": ["cm_1", "cm_2"],
    "episodes_under_care": ["cough"], "unsourced_quantities": [],
    "session_id": "sess_3", "created_at": iso("2026-03-18"),
}]

save_state(state)
print(f"Seeded {agent.STATE_FILE}")
print(f"  {len(state['memories'])} memories, {len(state['sessions'])} sessions, "
      f"{len(state['episodes'])} episodes, {len(state['commitments'])} commitments, "
      f"{len(state['pending_confirmations'])} pending confirmation")
