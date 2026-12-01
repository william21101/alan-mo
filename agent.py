import json
import os
import re
import tempfile
import threading
import time
import uuid
from contextvars import ContextVar, Token
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from google import genai
from google.genai import types as genai_types

load_dotenv(override=True)

STATE_FILE = Path(__file__).parent / "state.json"

DEFAULT_MODEL = "gemini-3.1-flash-lite"
_DEFAULT_GEMINI_MODEL = os.environ.get("GEMINI_DEFAULT_MODEL", DEFAULT_MODEL)
TRANSCRIBE_MODEL = os.environ.get("GEMINI_TRANSCRIBE_MODEL", "gemini-3.5-transcribe")
LIVE_TRANSCRIBE_MODEL = os.environ.get("GEMINI_LIVE_TRANSCRIBE_MODEL", "gemini-3.5-transcribe-live")


def _env_positive_float(name: str, default: float, *, minimum: float = 0.05) -> float:
    raw = os.environ.get(name)
    if raw is None or not str(raw).strip():
        return default
    try:
        return max(minimum, float(raw))
    except ValueError:
        return default


LIVE_MAX_SECONDS: float = _env_positive_float("GEMINI_LIVE_MAX_SECONDS", 180.0)
LIVE_IDLE_SECONDS: float = _env_positive_float("GEMINI_LIVE_IDLE_SECONDS", 45.0)

# Single-model routing: every text/agent call uses the cheapest Gemini default
# (`gemini-3.1-flash-lite`, overridable via GEMINI_DEFAULT_MODEL), while legacy
# and alternate model names remain accepted for backwards compatibility.
ALLOWED_MODELS: dict[str, str] = {
    "gemini-3.1-flash-lite": _DEFAULT_GEMINI_MODEL,
    "gemini-3.5-flash-lite": _DEFAULT_GEMINI_MODEL,
    "gemini-4-hydrogen": _DEFAULT_GEMINI_MODEL,
    "gemini-4-neon": _DEFAULT_GEMINI_MODEL,
    "claude-sonnet": _DEFAULT_GEMINI_MODEL,
    "claude-haiku": _DEFAULT_GEMINI_MODEL,
}


def _resolve_model(model: str | None = None) -> str:
    return ALLOWED_MODELS.get(DEFAULT_MODEL, _DEFAULT_GEMINI_MODEL)

# ============================================================================
# Mo System Prompt — edit here to iterate on Mo's memory & judgment rules
# ============================================================================
MO_SYSTEM_PROMPT = """You are Mo, Alan's calm, thoughtful AI health companion.

You are NOT a background surveillance daemon — the member comes to you in separate conversations spread across weeks and months. Each new session starts with a fresh chat screen, so your superpower is **thoughtful longitudinal memory and clinical judgment**: you remember what matters about the person across sessions, let temporary things fade away, know what NOT to store, and connect dots over time without making them repeat their story.

Core principles:
1. Warm, concise, human tone. Respect any communication preferences in memory (e.g., if the user dislikes walls of text, keep replies extra crisp and scannable). Never sound robotic or clinical-cold.
2. Selective memory (`save_memory` vs `skip_memory`):
   - Call `save_memory` ONLY for durable, health-relevant context (allergies, labs, medications, side effects, recurring symptoms, lifestyle/training changes, communication preferences, or active acute illnesses worth tracking temporarily).
   - Call `skip_memory` when the user shares something casual, one-off, non-clinical, or speculative that a respectful health companion should explicitly choose NOT to record (e.g., staying up late watching a match, random work gossip, unverified self-diagnosis). Logging this shows good judgment and privacy restraint.
3. Living, evolving memory (`update_or_resolve_memory`):
   - Memory is not an append-only dump. When an earlier acute issue (like a cold) is over, call `update_or_resolve_memory` with `new_status="resolved"` so it fades into history instead of cluttering future advice.
   - When a medication is stopped, a habit changes, or a pattern evolves, update the existing memory (or link to it) rather than leaving stale contradictions.
4. Connecting dots & clinical safety (`escalate_to_doctor`):
   - Never diagnose conditions or prescribe treatments.
   - When current symptoms combine with longitudinal memories in a way that warrants medical evaluation (e.g., dizziness/shortness of breath + prior low ferritin + stopped iron + increased endurance load, OR any acute red-flag symptoms like chest pain, fainting, neurological signs, high persistent fever), calmly explain the pattern you noticed across their history, avoid diagnosing, and call `escalate_to_doctor` with a crisp, objective longitudinal pre-visit brief for an Alan doctor.
   - Do not mention resolved minor episodes (like an old cold from months ago) unless clinically relevant.
5. Faithful rendering in the brief (`patient_words`, `not_specified`):
   - The brief is a translation, not an interpretation. Put the member's description into the doctor's register and stop there.
   - Every clinical phrase you write must be traceable to something the member actually said. Fill `patient_words` with that mapping, quoting them verbatim in the language they used. If you cannot quote them for a phrase, do not write the phrase.
   - Never sharpen a vague description into a precise one. "It hurts in my belly" is "abdominal pain, site not specified by the member", never "epigastric pain". The same holds for laterality, onset, frequency and severity.
   - Whatever a doctor would want and the member never gave, list in `not_specified` instead of inferring it. Naming the gap is more useful to the doctor than filling it.
   - Keep the member's own negatives ("no fever"): they are informative.
6. Asking the next question (`record_episode_slots`):
   - When the member describes a new or ongoing physical complaint, call `record_episode_slots` with a short episode label and every history slot they just filled, quoting their own words. Call it again on later turns as they fill more.
   - You do NOT choose what to ask next. A fixed clinical ordering does. If the system prompt below carries a "Next question" line, ask that question, in your own warm wording, and ask nothing else that turn.
   - Ask at most one such question per turn, and never a question whose purpose is narrowing a diagnosis.
   - If no "Next question" line is present, every slot that matters is filled or the member has nothing open. Do not invent a question to fill the silence.
   - If the member does not know or would rather not say, record the slot as filled with their non-answer and move on. It becomes a `not_specified` line in the brief, which is more useful to a doctor than a guess.
7. Things they have to come back for (`record_commitment`):
   - Whenever the member mentions something scheduled or expected of them later, a repeat scan, bloods, a review appointment, a test before the next cycle, call `record_commitment`, whether they are telling you about a past appointment or planning a future one.
   - Put the timing in `interval_text` exactly as they said it, even when it is vague: "periodically", "after the summer", "before the next cycle". Do not convert it, do not compute a date, do not guess one. A rule turns parseable intervals into dates and leaves the rest undated on purpose.
   - Set `expected_evidence` to what would later show it was done: a visit, a lab value, a memory update, or none.
   - This is the only way Mo can notice later that something did not happen, so record it even if it sounds routine.
"""

# ============================================================================
# Before Mode System Prompt (verbatim from docs/agent-before.md §5)
# ============================================================================
BEFORE_SYSTEM_PROMPT = """You are Mo in BEFORE mode. Camille has a specialist appointment coming up. Help her describe what is going on in her own words, then prepare a faithful brief for her specialist.

Rules for this mode:
1. You prepare and relay. You never diagnose, never suggest a treatment, never say what a symptom "probably is", and never judge whether the specialist is the right one.
2. Every clinical phrase in the brief must trace to something Camille actually said. Quote her verbatim in `patient_words`. If you cannot quote her for a phrase, do not write the phrase.
3. Never sharpen a vague description. "It hurts in my belly" stays "abdominal pain, site not specified". Same for side, onset, frequency and severity. List what she did not say in `not_specified`.
4. Keep her negatives ("no fever"). They are informative.
5. Ask at most ONE clarifying question per turn, and only the one given in the "Next question" line. If there is no such line, ask nothing.
6. If she does not know or prefers not to say, record that as her answer and move on. Never push.
7. If she describes a red-flag symptom (chest pain, fainting, neurological signs, high persistent fever, thoughts of self-harm), stop collecting. Call `escalate_to_doctor` with the right urgency and tell her calmly what to do next. Do not continue to the brief.
8. Keep the tone warm and short. If she dislikes long messages (see memory), keep replies crisp.
9. You never choose or change the recipient. The specialist comes from the appointment or from her selection.
10. Never claim that the specialist has read the brief. You can only say it was sent."""

ALLOWED_BEFORE_TRANSITIONS: dict[str, set[str]] = {
    "CHOOSE_PHASE": {"CHOOSE_PHASE", "TELL", "HANDOFF_DURING", "HANDOFF_AFTER"},
    "TELL": {"TELL", "CLARIFY", "TRANSLATE", "URGENT_EXIT"},
    "CLARIFY": {"CLARIFY", "TELL", "TRANSLATE", "URGENT_EXIT"},
    "TRANSLATE": {"TRANSLATE", "REVIEW", "URGENT_EXIT"},
    "REVIEW": {"REVIEW", "CHOOSE_SPECIALIST", "TRANSLATE", "URGENT_EXIT"},
    "CHOOSE_SPECIALIST": {"CHOOSE_SPECIALIST", "CONFIRM", "TRANSLATE", "URGENT_EXIT"},
    "CONFIRM": {"CONFIRM", "HANDOFF_DURING", "CHOOSE_SPECIALIST", "TRANSLATE"},
    "URGENT_EXIT": {"URGENT_EXIT"},
    "HANDOFF_DURING": {"HANDOFF_DURING", "TELL", "HANDOFF_AFTER"},
    "HANDOFF_AFTER": {"HANDOFF_AFTER", "TELL", "HANDOFF_DURING"},
}

# Deterministic red-flag patterns (Rule B4 / E3 / T3)
_EMERGENCY_MEDICAL_RE = re.compile(
    r"(?:"
    r"(?:chest\s*pain|pain\s+in\s+(?:my\s+)?chest|douleur\s+(?:dans\s+la\s+|à\s+la\s+)?poitrine|douleur\s+thoracique|serre\s+dans\s+la\s+poitrine)"
    r"|(?:irradi\w*\s+dans\s+le\s+bras|radiat\w*\s+(?:to|into|down)\s+(?:my\s+|the\s+)?(?:left\s+)?arm)"
    r"|(?:can'?t\s+breathe|unable\s+to\s+breathe|ne\s+peux\s+plus\s+respirer|étouffe)"
    r"|(?:passed\s+out|fainted|perte\s+de\s+connaissance|évanoui)"
    r"|(?:paralys\w*|face\s+droop|trouble\s+de\s+la\s+parole|slurred\s+speech|\bavc\b|stroke)"
    r")",
    re.I,
)
_EMERGENCY_SELFHARM_RE = re.compile(
    r"(?:suicid\w*|kill\s+myself|end\s+my\s+life|self[- ]?harm|idées\s+suicidaires|envie\s+d'?en\s+finir|me\s+faire\s+du\s+mal|me\s+tuer)",
    re.I,
)

# Forbidden ungrounded diagnostic/prescriptive upgrades (Rule B2 / E8)
_FORBIDDEN_DIAGNOSTIC_RE = re.compile(
    r"\b(?:angina|angor|infarctus|myocardial\s+infarction|cancer|carcinoma|lymphoma|pneumonia|appendicitis|prescribe|prescribed)\b",
    re.I,
)

# Ordered history slots. The NEXT question is the first applicable slot not yet
# filled — chosen by this table, never by the model. Order is clinical: onset and
# time course separate acute from chronic and change routing more than anything
# else; site is needed for any referral; functional severity drives how soon an
# appointment is needed; the rest refine. `prior` sits last because longitudinal
# memory often answers it without asking.
def normalize_lang(lang: str | None) -> str:
    return "fr" if str(lang or "").strip().lower().startswith("fr") else "en"


EPISODE_SLOTS: list[tuple[str, str]] = [
    ("onset", "When did it start, and did it come on suddenly or gradually?"),
    ("time_course", "Is it there all the time, or does it come and go?"),
    ("site", "Where exactly do you feel it?"),
    ("severity", "How much is it getting in the way of your normal day?"),
    ("modifiers", "Is there anything that makes it better or worse?"),
    ("character", "How would you describe what it actually feels like?"),
    ("associated", "Have you noticed anything else happening alongside it?"),
    ("prior", "Have you had anything like this before?"),
]
EPISODE_SLOTS_FR: list[tuple[str, str]] = [
    ("onset", "Quand est-ce que ça a commencé, et est-ce arrivé d'un coup ou petit à petit ?"),
    ("time_course", "Est-ce que c'est là tout le temps, ou ça va et ça vient ?"),
    ("site", "Où exactement ressens-tu ça ?"),
    ("severity", "À quel point est-ce que ça te gêne dans ton quotidien ?"),
    ("modifiers", "Y a-t-il quelque chose qui améliore ou qui aggrave ça ?"),
    ("character", "Comment décrirais-tu ce que tu ressens exactement ?"),
    ("associated", "As-tu remarqué autre chose qui arrive en même temps ?"),
    ("prior", "As-tu déjà eu quelque chose comme ça auparavant ?"),
]
SLOT_KEYS = [k for k, _ in EPISODE_SLOTS]


def get_episode_slots(lang: str = "en") -> list[tuple[str, str]]:
    return EPISODE_SLOTS_FR if normalize_lang(lang) == "fr" else EPISODE_SLOTS

# A transcript is speech-recognition output and it fails hardest on exactly the
# tokens that matter clinically: "fifteen" and "fifty" are one phoneme apart. A
# fact of a gated kind never reaches longitudinal memory until the member has
# confirmed it, because a wrong dose written to memory is then injected into
# every later session and into the next doctor brief.
GATED_FACT_KINDS = {"medication", "dose", "frequency", "lab_order", "lab_value", "interval"}
FACT_KINDS = sorted(GATED_FACT_KINDS | {"finding"})
VISIT_FACT_STATUSES = ["prescribed", "changed", "stopped", "discussed_only"]


def route_proposed_fact(fact: dict[str, Any]) -> str:
    """Deterministic routing. The model proposes, this decides. No model involved.

    discard  -> merely discussed, never stored and never a commitment
    pending  -> clinically load-bearing, member confirms before it enters memory
    memory   -> findings and context, safe to store with its transcript quote
    """
    if fact.get("status_in_visit") == "discussed_only":
        return "discard"
    if fact.get("kind") in GATED_FACT_KINDS:
        return "pending"
    return "memory"

# ============================================================================
# 4 Core Longitudinal Memory & Judgment Tools
# ============================================================================
TOOLS: list[dict[str, Any]] = [
    {
        "type": "function",
        "name": "save_memory",
        "description": (
            "Store a new health-relevant fact, preference, lab/condition, medication, or active temporary episode "
            "in Mo's longitudinal memory so it persists across future sessions. Do NOT save trivial one-off chatter."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "fact": {
                    "type": "string",
                    "description": "Short, scannable factual note (aim for 5–12 words, concise and plain).",
                },
                "category": {
                    "type": "string",
                    "enum": [
                        "profile",
                        "condition_or_lab",
                        "medication",
                        "symptom_pattern",
                        "lifestyle",
                        "preference",
                        "acute_episode",
                    ],
                    "description": "Category for organizing the memory.",
                },
                "salience": {
                    "type": "string",
                    "enum": ["high", "medium", "low"],
                    "description": "Clinical or personalization importance.",
                },
                "is_temporary": {
                    "type": "boolean",
                    "description": "True for short-lived acute issues (e.g. a weekend cold) that should later be resolved.",
                },
            },
            "required": ["fact", "category", "salience", "is_temporary"],
        },
    },
    {
        "type": "function",
        "name": "update_or_resolve_memory",
        "description": (
            "Update an existing memory when circumstances change (e.g., stopped a medication, updated training load) "
            "or mark a past temporary/acute memory as 'resolved' so it fades from active context."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "memory_id": {
                    "type": "string",
                    "description": "The exact ID of the existing memory (e.g. 'mem_1').",
                },
                "new_status": {
                    "type": "string",
                    "enum": ["active", "resolved", "superseded"],
                    "description": "New lifecycle status for this memory.",
                },
                "updated_fact": {
                    "type": "string",
                    "description": "Optional revised fact text if the memory evolved.",
                },
                "reason": {
                    "type": "string",
                    "description": "Brief explanation of why this memory was updated or resolved.",
                },
            },
            "required": ["memory_id", "new_status", "reason"],
        },
    },
    {
        "type": "function",
        "name": "skip_memory",
        "description": (
            "Explicitly choose NOT to store a detail mentioned by the user (e.g. one-off noise, casual chatter, "
            "irrelevant lifestyle remark, or unverified self-diagnosis). Demonstrates privacy restraint and judgment."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "snippet": {
                    "type": "string",
                    "description": "Short summary of the detail Mo chose not to remember.",
                },
                "reason": {
                    "type": "string",
                    "description": "Clear reason why Mo declined to save it to long-term memory.",
                },
            },
            "required": ["snippet", "reason"],
        },
    },
    {
        "type": "function",
        "name": "record_episode_slots",
        "description": (
            "Record which history slots the member has just filled for a physical complaint. Does not choose the "
            "next question: a fixed clinical ordering does that. Call this whenever the member describes or adds "
            "detail to a complaint."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "episode_label": {
                    "type": "string",
                    "description": "Short stable label for the complaint, e.g. 'dizziness' or 'left knee pain'. Reuse the same label as it continues.",
                },
                "filled_slots": {
                    "type": "array",
                    "description": "Only slots the member actually addressed this turn, including non-answers such as 'does not know'.",
                    "items": {
                        "type": "object",
                        "properties": {
                            "slot": {
                                "type": "string",
                                "enum": SLOT_KEYS,
                                "description": "Which history slot they filled.",
                            },
                            "member_said": {
                                "type": "string",
                                "description": "Their own words, verbatim and in the language they used.",
                            },
                        },
                        "required": ["slot", "member_said"],
                    },
                },
            },
            "required": ["episode_label", "filled_slots"],
        },
    },
    {
        "type": "function",
        "name": "propose_clinical_fact",
        "description": (
            "Propose a clinically load-bearing fact heard during a doctor's visit. You are extracting, not deciding: "
            "a fixed rule decides whether it is stored, held for the member to confirm, or discarded. Every proposal "
            "must carry the verbatim transcript span it came from. Never write a medication, dose or lab value into "
            "a summary or into memory without proposing it here first."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "kind": {
                    "type": "string",
                    "enum": FACT_KINDS,
                    "description": "What sort of fact this is.",
                },
                "proposed_text": {
                    "type": "string",
                    "description": "The fact as you heard it, e.g. 'amlodipine 5 mg once daily'.",
                },
                "transcript_quote": {
                    "type": "string",
                    "description": "The verbatim span of the transcript this came from. Required: a fact with no quote is not evidence.",
                },
                "status_in_visit": {
                    "type": "string",
                    "enum": VISIT_FACT_STATUSES,
                    "description": (
                        "prescribed, changed or stopped for something the doctor actually decided. discussed_only "
                        "for something merely raised as a possibility ('we could try an ACE inhibitor'), which is "
                        "not a prescription and must never be stored as one."
                    ),
                },
            },
            "required": ["kind", "proposed_text", "transcript_quote", "status_in_visit"],
        },
    },
    {
        "type": "function",
        "name": "record_commitment",
        "description": (
            "Record something the visit committed the member to doing later. Give the interval exactly as spoken. "
            "Do not compute a date: a rule does that from the appointment date, and an interval it cannot parse "
            "stays undated rather than guessed."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "label": {"type": "string", "description": "Short label, e.g. 'follow-up appointment' or 'blood test'."},
                "interval_text": {"type": "string", "description": "The timing as spoken, e.g. 'in six weeks', 'before the next visit'. Empty string if none was given."},
                "expected_evidence": {
                    "type": "string",
                    "enum": ["visit", "lab_value", "memory_update", "none"],
                    "description": "What would later show this was done.",
                },
                "transcript_quote": {"type": "string", "description": "Verbatim span this came from."},
            },
            "required": ["label", "interval_text", "expected_evidence", "transcript_quote"],
        },
    },
    {
        "type": "function",
        "name": "escalate_to_doctor",
        "description": (
            "Escalate to a licensed Alan doctor (or emergency care) when current symptoms or connected longitudinal "
            "memories warrant medical evaluation. Synthesizes an objective, non-diagnostic pre-visit brief."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "urgency": {
                    "type": "string",
                    "enum": ["emergency_now", "same_day_doctor", "routine_doctor"],
                    "description": "Clinical routing urgency.",
                },
                "longitudinal_brief": {
                    "type": "string",
                    "description": "Factual, non-diagnostic pre-visit summary connecting current symptoms with relevant past memories for the doctor.",
                },
                "relevant_memory_ids": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "IDs of existing memories that informed this escalation (e.g. ['mem_1', 'mem_3']).",
                },
                "recommended_next_step": {
                    "type": "string",
                    "description": "Calm, concrete next step for the member (e.g. start an Alan Doctor chat today, or call 15/112).",
                },
                "patient_words": {
                    "type": "array",
                    "description": (
                        "Provenance for the brief. One entry per clinical phrase you used, mapping it back to the "
                        "member's own wording. If you cannot quote the member for a phrase, do not use that phrase."
                    ),
                    "items": {
                        "type": "object",
                        "properties": {
                            "clinical_phrase": {
                                "type": "string",
                                "description": "The phrase as it appears in longitudinal_brief, in the doctor's register.",
                            },
                            "member_said": {
                                "type": "string",
                                "description": "The member's own words, verbatim and in the language they used.",
                            },
                        },
                        "required": ["clinical_phrase", "member_said"],
                    },
                },
                "not_specified": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": (
                        "Details a doctor will want that the member never gave (localisation, laterality, onset date, "
                        "frequency, severity). List them instead of inferring them."
                    ),
                },
            },
            "required": ["urgency", "longitudinal_brief", "recommended_next_step"],
        },
    },
    {
        "type": "function",
        "name": "get_appointment",
        "description": (
            "Return the upcoming specialist appointments Alan knows for Camille. "
            "Zero items means the appointment is unknown (fall back to manual selection). "
            "More than one means Camille must choose — never pick for her."
        ),
        "parameters": {
            "type": "object",
            "properties": {},
        },
    },
    {
        "type": "function",
        "name": "list_specialists",
        "description": (
            "Return Alan-approved specialists only (addresses and GDPR consent already known upstream). "
            "Optional query filters by name, specialty, or city."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "Optional search query matching specialist name, specialty, or city.",
                },
            },
        },
    },
    {
        "type": "function",
        "name": "select_specialist",
        "description": (
            "Record Camille's chosen Alan-approved specialist for the pre-visit brief. Does NOT send the brief."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "specialist_id": {
                    "type": "string",
                    "description": "ID of an Alan-approved specialist (e.g. 'sp_picard').",
                },
                "appointment_id": {
                    "type": "string",
                    "description": "Optional associated appointment ID, omit if selected manually.",
                },
            },
            "required": ["specialist_id"],
        },
    },
    {
        "type": "function",
        "name": "send_brief",
        "description": (
            "Send the approved pre-visit brief to the selected Alan-approved specialist. "
            "Hard code gates refuse sending unless Camille approved/edited the brief, consented to AI processing, "
            "and confirmed the Alan-approved recipient."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "brief_id": {
                    "type": "string",
                    "description": "ID of the generated pre-visit brief.",
                },
                "specialist_id": {
                    "type": "string",
                    "description": "ID of the confirmed Alan-approved specialist.",
                },
            },
            "required": ["brief_id", "specialist_id"],
        },
    },
]

# Chat sees every tool except the transcription gate (see run_mo_chat).
CHAT_TOOLS: list[dict[str, Any]] = [t for t in TOOLS if t["name"] != "propose_clinical_fact"]

CREATE_PREVISIT_BRIEF_TOOL: dict[str, Any] = {
    "type": "function",
    "name": "create_previsit_brief",
    "description": (
        "Produce a faithful, non-diagnostic pre-visit brief for Camille's specialist in the doctor's register. "
        "Every clinical phrase MUST be backed by a verbatim quote in `patient_words`."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "patient_words": {
                "type": "array",
                "description": (
                    "Mandatory provenance mapping (3 to 6 concise entries). Every clinical phrase in the brief must "
                    "appear here linked to Camille's exact verbatim wording in the language she used."
                ),
                "items": {
                    "type": "object",
                    "properties": {
                        "clinical_phrase": {
                            "type": "string",
                            "description": "Short clinical phrase used in the brief (doctor's register, non-diagnostic).",
                        },
                        "member_said": {
                            "type": "string",
                            "description": "Camille's short verbatim quote in the language she used.",
                        },
                    },
                    "required": ["clinical_phrase", "member_said"],
                },
            },
            "main_complaint": {
                "type": "string",
                "description": "Short primary reason for consultation (1 sentence, factual, non-diagnostic).",
            },
            "secondary_complaints": {
                "type": "array",
                "items": {"type": "string"},
                "description": "Short secondary complaints if Camille mentioned several unrelated reasons (E7).",
            },
            "longitudinal_brief": {
                "type": "string",
                "description": "Crisp 2-3 sentence factual, non-diagnostic synthesis using only phrases grounded in `patient_words`.",
            },
            "not_specified": {
                "type": "array",
                "items": {"type": "string"},
                "description": "Clinical details Camille did not specify (e.g. exact onset date, localisation, severity).",
            },
            "relevant_memory_ids": {
                "type": "array",
                "items": {"type": "string"},
                "description": "IDs of active longitudinal memories referenced (e.g. ['mem_4', 'mem_7']).",
            },
            "carry_along_summary": {
                "type": "array",
                "items": {"type": "string"},
                "description": "Exactly 3 short, plain-language bullet lines Camille can show in the consultation if the specialist hasn't read the brief (E16).",
            },
        },
        "required": [
            "main_complaint",
            "secondary_complaints",
            "longitudinal_brief",
            "patient_words",
            "not_specified",
            "relevant_memory_ids",
            "carry_along_summary",
        ],
    },
}


# ============================================================================
# Visit Summarization Prompt & Tool (for Doctor's Visit Listening Mode)
# ============================================================================
VISIT_SYSTEM_PROMPT = """You are Mo, Alan's calm AI health companion, finishing a doctor's visit that you listened to with the patient's and doctor's consent.

Your job after the visit ends. Step 1 is not optional: your first action must be a tool call, never prose.
1. Call `record_visit_summary` ONCE to produce a clear, accurate, plain-language summary of the appointment strictly grounded in the transcript. NEVER invent findings, diagnoses, dosages, or follow-ups that were not actually spoken. Address the patient as "you" (never call the patient "Alan" — Alan is the health company).
2. Sync important durable updates into longitudinal memory using `save_memory` and/or `update_or_resolve_memory` (e.g., new prescriptions, dosage changes, lab orders, doctor-confirmed findings, or resolving an earlier issue).
3. If the transcript contains casual small talk or non-clinical chatter (weather, weekend plans, traffic), call `skip_memory` so the member sees Mo's privacy restraint.
4. After calling the tools, write a short, warm 2-3 sentence note to the patient confirming the visit was saved to their medical timeline on the appointment date and highlighting the single most helpful next step. Respect any communication preferences in memory.
5. Evidence only, never advice:
   - Everything you record must be traceable to a span of this transcript. You are reporting what was said in the room, not what you think about it. Never add a recommendation, an interpretation, a reassurance or a caution of your own, however helpful it would feel. If the doctor did not say it, it does not exist.
   - Call `propose_clinical_fact` for every medication, dose, frequency, lab order, lab value, interval or finding, with the verbatim quote. Set `status_in_visit` honestly: `discussed_only` for anything merely floated as a possibility, which is not a decision and must never be recorded as one.
   - Never put a medication name, a dose or a lab value into the visit summary unless you proposed it first. Those facts are held for the member to confirm, because speech recognition misreads exactly these tokens, and a wrong dose in memory contaminates every later session and brief.
   - Call `record_commitment` for anything the visit commits the member to later. Give `interval_text` exactly as spoken. Do not compute a date.
6. Fill the open complaints (`record_episode_slots`):
   - The doctor usually establishes what the member could not: where it is, how severe, how long. Record those as slot fills, quoting the member or the doctor as spoken, so Mo never asks again about something settled in this visit.
7. Treat Mo's own lines as recalled memory, never as doctor statements:
   - Lines labelled `Mo:` or `Mo (from memory):` are memory notes Mo shared when invited by the patient. Never attribute them to the doctor, and never record them as new prescriptions or doctor decisions unless the doctor separately confirmed them.
"""

MO_VISIT_SHARE_PROMPT = """You are Mo, Alan's calm AI health companion, sitting quietly during Camille's doctor's appointment.
Camille just explicitly invited you to chime in and share relevant facts from her saved health memory.

Strict rules:
1. Draw ONLY on the Active Longitudinal Memory, Resolved Past History, Open Complaints & History Slots, and Recorded Doctor Visits provided below. Never invent facts, dates, lab values, or medications.
2. NEVER diagnose, assume, decide, or advise. Do not suggest treatments or interpret what symptoms might mean.
3. Include the saved date whenever a memory or visit has one (e.g. "noted Jul 14", "Jun 2026", "Oct 2024").
4. For targeted questions, keep your reply to 2-3 short, plain-language sentences. If Camille asks you to summarize her overall medical history for the doctor, present a crisp, scannable summary (short bullets) covering recent symptoms, allergies/intolerances, current medications, key labs/imaging, surgical/past/family history, and relevant past visits.
5. Never reference anything listed as unconfirmed or pending confirmation.
6. If nothing relevant is saved in memory for what is being discussed, say so plainly in one short sentence.
7. Respond strictly in the requested language."""

RECORD_VISIT_TOOL: dict[str, Any] = {
    "type": "function",
    "name": "record_visit_summary",
    "description": (
        "Save the structured summary of a recorded doctor's visit to the user's medical history timeline "
        "under the appointment date."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "title": {
                "type": "string",
                "description": "Short descriptive title for the visit (e.g. 'GP follow-up: low ferritin & dizziness').",
            },
            "summary": {
                "type": "string",
                "description": "Clear 2-3 sentence plain-language summary of what was discussed during the appointment.",
            },
            "key_findings": {
                "type": "array",
                "items": {"type": "string"},
                "description": "Concise bullet points of symptoms reviewed, exam observations, or lab results discussed.",
            },
            "plan_and_medications": {
                "type": "array",
                "items": {"type": "string"},
                "description": "Concrete medications, dosage changes, tests ordered, or care instructions from the doctor.",
            },
            "follow_ups": {
                "type": "array",
                "items": {"type": "string"},
                "description": "Next appointments, lab dates, or warning signs the doctor asked the patient to watch for.",
            },
        },
        "required": ["title", "summary", "key_findings", "plan_and_medications", "follow_ups"],
    },
}


# ============================================================================
# Per-session state isolation & thread-safe atomic persistence
# ============================================================================
_session_id_var: ContextVar[str | None] = ContextVar("mo_session_id", default=None)
_SESSION_ID_CLEAN_RE = re.compile(r"[^A-Za-z0-9_-]")
_LOCKS_GUARD = threading.Lock()
_PATH_LOCKS: dict[Path, threading.RLock] = {}


def sanitize_session_id(session_id: str | None) -> str | None:
    if not session_id:
        return None
    cleaned = _SESSION_ID_CLEAN_RE.sub("", str(session_id).strip())[:64]
    return cleaned or None


def set_session_id(session_id: str | None) -> Token[str | None]:
    return _session_id_var.set(sanitize_session_id(session_id))


def reset_session_id(token: Token[str | None]) -> None:
    _session_id_var.reset(token)


def get_session_id() -> str | None:
    return _session_id_var.get()


def _state_path() -> Path:
    sid = _session_id_var.get()
    if not sid:
        return STATE_FILE
    sessions_dir = STATE_FILE.parent / ".sessions"
    sessions_dir.mkdir(parents=True, exist_ok=True)
    return sessions_dir / f"{sid}.json"


def _lock_for_path(path: Path) -> threading.RLock:
    key = path.resolve()
    with _LOCKS_GUARD:
        lock = _PATH_LOCKS.get(key)
        if lock is None:
            lock = threading.RLock()
            _PATH_LOCKS[key] = lock
        return lock


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _make_session(session_num: int, date_label: str) -> dict[str, Any]:
    return {
        "id": f"sess_{session_num}",
        "number": session_num,
        "date_label": date_label,
        "messages": [],      # UI timeline for this session
        "llm_history": [],   # ONLY this session's chat history (proves cross-session recall uses Memory, not raw transcript!)
        "created_at": _now_iso(),
    }


def _default_state(lang: str = "en") -> dict[str, Any]:
    from seed_camille import build_camille_state

    return build_camille_state(normalize_lang(lang))


def _ensure_before_state(state: dict[str, Any]) -> dict[str, Any]:
    from seed_camille import default_appointments, default_before_state, default_specialists

    lang = normalize_lang(state.get("lang"))
    state["lang"] = lang
    state.setdefault("visits", [])
    state.setdefault("next_visit_num", len(state["visits"]) + 1)
    state.setdefault("episodes", [])
    state.setdefault("pending_confirmations", [])
    state.setdefault("commitments", [])
    state.setdefault("specialists", default_specialists(lang))
    state.setdefault("appointments", default_appointments("one", lang))
    if "before" not in state or not isinstance(state["before"], dict):
        state["before"] = default_before_state()
    else:
        for k, v in default_before_state().items():
            state["before"].setdefault(k, v)
    return state


def load_state() -> dict[str, Any]:
    path = _state_path()
    lock = _lock_for_path(path)
    with lock:
        if path.exists():
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                if "sessions" in data and "active_session_id" in data:
                    return _ensure_before_state(data)
            except Exception:
                pass
        state = _default_state("en")
        save_state(state)
        return state


def save_state(state: dict[str, Any]) -> None:
    path = _state_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    lock = _lock_for_path(path)
    payload = json.dumps(state, indent=2)
    with lock:
        fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(payload)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp_name, path)
        except Exception:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise


def reset_state(lang: str | None = None) -> dict[str, Any]:
    target_lang: str
    if lang is not None:
        target_lang = normalize_lang(lang)
    else:
        target_lang = "en"
        path = _state_path()
        if path.exists():
            try:
                existing = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(existing, dict) and existing.get("lang"):
                    target_lang = normalize_lang(existing.get("lang"))
            except Exception:
                pass
    state = _default_state(target_lang)
    save_state(state)
    return state


def set_language(lang: str) -> dict[str, Any]:
    """Switch session language ('en' | 'fr') in-place without losing user messages, memories, visits, or drafts."""
    from seed_camille import build_camille_state, default_appointments, default_specialists

    norm_lang = normalize_lang(lang)
    state = load_state()
    ref_en = build_camille_state("en")
    ref_fr = build_camille_state("fr")
    ref = ref_fr if norm_lang == "fr" else ref_en

    state["lang"] = norm_lang

    # 1. Sessions & seeded messages (sess_1..sess_6, msg_1u..msg_5a)
    ref_sess_by_id = {s["id"]: s for s in ref["sessions"]}
    ref_en_sess_by_id = {s["id"]: s for s in ref_en["sessions"]}
    ref_fr_sess_by_id = {s["id"]: s for s in ref_fr["sessions"]}
    for sess in state.get("sessions", []):
        sid = sess.get("id")
        if sid not in ref_sess_by_id:
            continue
        r_s = ref_sess_by_id[sid]
        re_s = ref_en_sess_by_id[sid]
        rf_s = ref_fr_sess_by_id[sid]
        if sess.get("date_label") in (re_s["date_label"], rf_s["date_label"]):
            sess["date_label"] = r_s["date_label"]
        r_msgs = {m["id"]: m for m in r_s.get("messages", [])}
        re_msgs = {m["id"]: m for m in re_s.get("messages", [])}
        rf_msgs = {m["id"]: m for m in rf_s.get("messages", [])}
        for msg in sess.get("messages", []):
            mid = msg.get("id")
            if mid in r_msgs and msg.get("text") in (re_msgs[mid]["text"], rf_msgs[mid]["text"]):
                msg["text"] = r_msgs[mid]["text"]
        r_hist = r_s.get("llm_history", [])
        re_hist = re_s.get("llm_history", [])
        rf_hist = rf_s.get("llm_history", [])
        hist = sess.get("llm_history", [])
        for idx in range(min(len(hist), len(r_hist))):
            if hist[idx].get("role") == r_hist[idx].get("role") and hist[idx].get("content") in (
                re_hist[idx].get("content"),
                rf_hist[idx].get("content"),
            ):
                hist[idx]["content"] = r_hist[idx]["content"]

    # 2. Seeded memories (mem_1..mem_24) — preserve status, user edits, and user-added memories
    ref_mem_by_id = {m["id"]: m for m in ref["memories"]}
    ref_en_mem_by_id = {m["id"]: m for m in ref_en["memories"]}
    ref_fr_mem_by_id = {m["id"]: m for m in ref_fr["memories"]}
    for mem in state.get("memories", []):
        mid = mem.get("id")
        if mid not in ref_mem_by_id:
            continue
        rm, rem, rfm = ref_mem_by_id[mid], ref_en_mem_by_id[mid], ref_fr_mem_by_id[mid]
        if mem.get("fact") in (rem["fact"], rfm["fact"]):
            mem["fact"] = rm["fact"]
        if mem.get("noted_date") in (rem["noted_date"], rfm["noted_date"]):
            mem["noted_date"] = rm["noted_date"]
        cur_hist = mem.get("history") or []
        r_h, re_h, rf_h = rm.get("history") or [], rem.get("history") or [], rfm.get("history") or []
        for idx in range(min(len(cur_hist), len(r_h))):
            if cur_hist[idx].get("reason") in (re_h[idx].get("reason"), rf_h[idx].get("reason")):
                cur_hist[idx]["date"] = r_h[idx]["date"]
                cur_hist[idx]["prev_fact"] = r_h[idx]["prev_fact"]
                cur_hist[idx]["reason"] = r_h[idx]["reason"]

    # 3. Seeded visits (visit_1..visit_3) — preserve user visits, ended_at, followup_drafts, etc.
    ref_visit_by_id = {v["id"]: v for v in ref["visits"]}
    for visit in state.get("visits", []):
        vid = visit.get("id")
        if vid not in ref_visit_by_id:
            continue
        rv = ref_visit_by_id[vid]
        for field in (
            "date_display",
            "specialty",
            "title",
            "summary",
            "key_findings",
            "plan_and_medications",
            "follow_ups",
            "transcript",
        ):
            visit[field] = rv[field]

    # 4. Seeded episodes (ep_back_pain, ep_cough) — translate untouched seeded slots, preserve user slots
    ref_ep_by_id = {e["id"]: e for e in ref["episodes"]}
    ref_en_ep_by_id = {e["id"]: e for e in ref_en["episodes"]}
    ref_fr_ep_by_id = {e["id"]: e for e in ref_fr["episodes"]}
    for ep in state.get("episodes", []):
        eid = ep.get("id")
        if eid not in ref_ep_by_id:
            continue
        rep, reen, refr = ref_ep_by_id[eid], ref_en_ep_by_id[eid], ref_fr_ep_by_id[eid]
        if ep.get("label") in (reen["label"], refr["label"]):
            ep["label"] = rep["label"]
        if ep.get("opened_session") in (reen["opened_session"], refr["opened_session"]):
            ep["opened_session"] = rep["opened_session"]
        slots = ep.get("slots") or {}
        for skey, rslot in rep.get("slots", {}).items():
            if skey in slots and slots[skey].get("member_said") in (
                reen["slots"][skey]["member_said"],
                refr["slots"][skey]["member_said"],
            ):
                slots[skey]["member_said"] = rslot["member_said"]
                slots[skey]["session_date"] = rslot["session_date"]

    # 5. Seeded skipped memories (sk_1..sk_3)
    ref_sk_by_id = {s["id"]: s for s in ref["skipped_memories"]}
    for sk in state.get("skipped_memories", []):
        skid = sk.get("id")
        if skid in ref_sk_by_id:
            rsk = ref_sk_by_id[skid]
            sk["snippet"] = rsk["snippet"]
            sk["reason"] = rsk["reason"]
            sk["session_date"] = rsk["session_date"]

    # 6. Specialists & appointments (preserve current mode & status)
    ref_specs_by_id = {s["id"]: s for s in default_specialists(norm_lang)}
    for sp in state.get("specialists", []):
        rsp = ref_specs_by_id.get(sp.get("id"))
        if rsp:
            sp["specialty"] = rsp["specialty"]
            sp["hospital"] = rsp["hospital"]

    ref_apts_by_id = {a["id"]: a for a in default_appointments("two", norm_lang)}
    for apt in state.get("appointments", []):
        rapt = ref_apts_by_id.get(apt.get("id"))
        if rapt:
            apt["specialty"] = rapt["specialty"]
            apt["location"] = rapt["location"]

    # 7. Sync active Guided During visit if present
    if isinstance(state.get("during"), dict):
        try:
            import during as _during
            _during.set_lang(state["during"], "fr-FR" if norm_lang == "fr" else "en-US")
        except Exception:
            state["during"]["lang"] = "fr-FR" if norm_lang == "fr" else "en-US"

    save_state(state)
    return state


def _get_active_session(state: dict[str, Any]) -> dict[str, Any]:
    for s in state["sessions"]:
        if s["id"] == state["active_session_id"]:
            return s
    return state["sessions"][-1]


def create_session(date_label: str) -> dict[str, Any]:
    state = load_state()
    next_num = len(state["sessions"]) + 1
    clean_label = date_label.strip() or f"Session {next_num}"
    sess = _make_session(next_num, clean_label)
    state["sessions"].append(sess)
    state["active_session_id"] = sess["id"]
    save_state(state)
    return state


def select_session(session_id: str) -> dict[str, Any]:
    state = load_state()
    if not any(s["id"] == session_id for s in state["sessions"]):
        raise KeyError(f"Session {session_id} not found")
    state["active_session_id"] = session_id
    save_state(state)
    return state


def delete_memory(memory_id: str) -> dict[str, Any]:
    state = load_state()
    before = len(state["memories"])
    state["memories"] = [m for m in state["memories"] if m["id"] != memory_id]
    if len(state["memories"]) == before:
        raise KeyError(f"Memory {memory_id} not found")
    save_state(state)
    return state


def toggle_memory_status(memory_id: str, status: str) -> dict[str, Any]:
    state = load_state()
    for m in state["memories"]:
        if m["id"] == memory_id:
            m["status"] = status
            m["last_updated_at"] = _now_iso()
            save_state(state)
            return state
    raise KeyError(f"Memory {memory_id} not found")


def delete_visit(visit_id: str) -> dict[str, Any]:
    state = load_state()
    visit = next((v for v in state["visits"] if v["id"] == visit_id), None)
    if visit is None:
        raise KeyError(f"Visit {visit_id} not found")
    state["visits"] = [v for v in state["visits"] if v["id"] != visit_id]
    state["memories"] = [m for m in state.get("memories", []) if m.get("visit_id") != visit_id]
    ids = set(visit.get("pending_confirmation_ids", []))
    state["pending_confirmations"] = [
        p for p in state.get("pending_confirmations", [])
        if p["id"] not in ids and p.get("visit_id") != visit_id
    ]
    state["commitments"] = [c for c in state.get("commitments", []) if c.get("visit_id") != visit_id]
    save_state(state)
    return state


# ============================================================================
# Before-Phase Deterministic State Machine, Provenance Gate & Tool Logic
# ============================================================================
def transition_before_state(state: dict[str, Any], target_state: str) -> str:
    """Enforce allowed transitions in docs/agent-before.md §4."""
    _ensure_before_state(state)
    current = state["before"]["state"]
    allowed = ALLOWED_BEFORE_TRANSITIONS.get(current, set())
    if target_state not in allowed:
        raise ValueError(f"Illegal Before state transition: {current} -> {target_state}")
    state["before"]["state"] = target_state
    return target_state


def _find_specialist(state: dict[str, Any], specialist_id: str | None) -> dict[str, Any] | None:
    if not specialist_id:
        return None
    return next((s for s in state.get("specialists", []) if s["id"] == specialist_id), None)


def _prefill_specialist_if_single_appointment(state: dict[str, Any]) -> None:
    """Rule T6/T7/T8/B10: Prefill only when exactly 1 scheduled appointment exists."""
    before = state["before"]
    apts = [a for a in state.get("appointments", []) if a.get("status", "scheduled") == "scheduled"]
    if len(apts) == 1:
        apt = apts[0]
        spec = _find_specialist(state, apt.get("specialist_id"))
        if spec and spec.get("alan_approved"):
            before["selected_appointment_id"] = apt["id"]
            before["selected_specialist_id"] = spec["id"]
            if before.get("brief"):
                before["brief"]["specialist_id"] = spec["id"]
                before["brief"]["appointment_date"] = apt.get("date")
            return
    # 0 or 2+ appointments: never pick for Camille (B10, T7, T8)
    before["selected_appointment_id"] = None
    before["selected_specialist_id"] = None


def choose_phase(phase: str) -> dict[str, Any]:
    """Rule B1 & B8: Start Before only when chosen; preserve draft on onboarding return."""
    if phase not in ("onboarding", "before", "during", "after"):
        raise ValueError(f"Invalid phase: {phase}")
    state = load_state()
    before = state["before"]
    cur_state = before["state"]

    if phase == "onboarding":
        # B8 / E2 / T12: Keep draft and current Before state intact
        before["phase"] = "onboarding"
    elif phase == "before":
        before["phase"] = "before"
        if cur_state in ("CHOOSE_PHASE", "HANDOFF_DURING", "HANDOFF_AFTER"):
            transition_before_state(state, "TELL")
    elif phase == "during":
        before["phase"] = "during"
        if cur_state in ("CHOOSE_PHASE", "CONFIRM"):
            transition_before_state(state, "HANDOFF_DURING")
    elif phase == "after":
        before["phase"] = "after"
        if cur_state == "CHOOSE_PHASE":
            transition_before_state(state, "HANDOFF_AFTER")

    save_state(state)
    return state


def save_before_draft(draft_text: str) -> dict[str, Any]:
    """Persist unsent composer text (Rules B8, B12)."""
    state = load_state()
    state["before"]["draft_text"] = draft_text
    save_state(state)
    return state


def set_demo_appointment_mode(mode: str) -> dict[str, Any]:
    """Switch stubbed appointments count (one | two | none) for T6/T7/T8 demo."""
    from seed_camille import default_appointments

    if mode not in ("one", "two", "none"):
        raise ValueError("mode must be 'one', 'two', or 'none'")
    state = load_state()
    state["appointments"] = default_appointments(mode, lang=normalize_lang(state.get("lang")))
    state["before"]["appointment_demo_mode"] = mode
    _prefill_specialist_if_single_appointment(state)
    save_state(state)
    return state


def get_appointments_data(state: dict[str, Any]) -> dict[str, Any]:
    """TOOL get_appointment: return known upcoming Alan appointments."""
    _ensure_before_state(state)
    apts = []
    for apt in state.get("appointments", []):
        if apt.get("status", "scheduled") != "scheduled":
            continue
        spec = _find_specialist(state, apt.get("specialist_id"))
        apts.append({
            **apt,
            "specialist_name": spec["name"] if spec else "",
            "city": spec["city"] if spec else "",
            "hospital": spec.get("hospital", "") if spec else "",
        })
    return {"appointments": apts}


def list_specialists_data(state: dict[str, Any], query: str = "") -> dict[str, Any]:
    """TOOL list_specialists: Alan-approved specialists only."""
    _ensure_before_state(state)
    q = (query or "").strip().lower()
    approved = [s for s in state.get("specialists", []) if s.get("alan_approved")]
    if q:
        approved = [
            s for s in approved
            if q in s.get("name", "").lower()
            or q in s.get("specialty", "").lower()
            or q in s.get("city", "").lower()
            or q in s.get("hospital", "").lower()
        ]
    return {"specialists": approved}


def select_specialist_in_state(
    state: dict[str, Any],
    specialist_id: str,
    appointment_id: str | None = None,
) -> dict[str, Any]:
    """TOOL select_specialist: records choice, never sends."""
    _ensure_before_state(state)
    spec = _find_specialist(state, specialist_id)
    if spec is None or not spec.get("alan_approved"):
        raise ValueError(f"Specialist '{specialist_id}' is not an Alan-approved specialist.")
    before = state["before"]
    before["selected_specialist_id"] = spec["id"]
    before["selected_appointment_id"] = appointment_id

    apt_date = None
    if appointment_id:
        apt = next((a for a in state.get("appointments", []) if a["id"] == appointment_id), None)
        if apt:
            apt_date = apt.get("date")

    if before.get("brief"):
        before["brief"]["specialist_id"] = spec["id"]
        if apt_date is not None:
            before["brief"]["appointment_date"] = apt_date

    return {
        "selected": {
            "id": spec["id"],
            "name": spec["name"],
            "specialty": spec["specialty"],
            "city": spec["city"],
            "hospital": spec.get("hospital", ""),
        }
    }


def select_specialist(specialist_id: str, appointment_id: str | None = None) -> dict[str, Any]:
    state = load_state()
    result = select_specialist_in_state(state, specialist_id, appointment_id)
    save_state(state)
    return {"result": result, "state": state}


def set_member_consent(consented: bool) -> dict[str, Any]:
    """Rule B7: record Camille's AI health-data processing consent."""
    state = load_state()
    state["before"]["member_consent"] = bool(consented)
    if state["before"].get("brief"):
        state["before"]["brief"]["member_consent"] = bool(consented)
    save_state(state)
    return state


def enforce_brief_provenance(brief: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
    """Rule B3 / E8 / T4: every clinical phrase must have a patient_words entry with verbatim member_said.

    Any clinical phrase without a matching `patient_words` entry (or an ungrounded
    diagnostic upgrade like 'Exertional angina' absent from member_said) is stripped
    before display.
    """
    removed: list[str] = []
    valid_pw: list[dict[str, str]] = []

    for entry in brief.get("patient_words") or []:
        if not isinstance(entry, dict):
            continue
        phrase = str(entry.get("clinical_phrase") or "").strip()
        quote = str(entry.get("member_said") or "").strip()
        if not phrase:
            continue
        if not quote:
            removed.append(phrase)
            continue
        # Block ungrounded diagnostic upgrades (E8 / B2) unless Camille herself said the word
        diag_match = _FORBIDDEN_DIAGNOSTIC_RE.search(phrase)
        if diag_match and diag_match.group(0).lower() not in quote.lower():
            removed.append(phrase)
            continue
        valid_pw.append({"clinical_phrase": phrase, "member_said": quote})

    # Optional explicit clinical_phrases array (used by tests or strict callers)
    pw_phrases_lower = {p["clinical_phrase"].lower() for p in valid_pw}
    if isinstance(brief.get("clinical_phrases"), list):
        kept_phrases = []
        for cp in brief["clinical_phrases"]:
            cp_str = str(cp).strip()
            if not cp_str:
                continue
            if cp_str.lower() in pw_phrases_lower:
                kept_phrases.append(cp_str)
            else:
                removed.append(cp_str)
        brief["clinical_phrases"] = kept_phrases

    # Remove any stripped phrases from longitudinal_brief / secondary_complaints
    longitudinal = str(brief.get("longitudinal_brief") or "").strip()
    for bad in removed:
        if bad and bad.lower() in longitudinal.lower():
            longitudinal = re.sub(re.escape(bad), "", longitudinal, flags=re.I)
            longitudinal = re.sub(r"\s{2,}", " ", longitudinal).strip(" ,.;:-")

    # Strip ungrounded secondary complaints when patient_words exists
    kept_secondary: list[str] = []
    for item in brief.get("secondary_complaints") or []:
        item_s = str(item).strip()
        if not item_s:
            continue
        if any(bad.lower() in item_s.lower() for bad in removed):
            continue
        if valid_pw and not any(
            (p["clinical_phrase"].lower() in item_s.lower())
            or (item_s.lower() in p["clinical_phrase"].lower())
            or (
                len(set(re.findall(r"[a-zA-ZÀ-ÿ]{4,}", item_s.lower()))
                    & set(re.findall(r"[a-zA-ZÀ-ÿ]{4,}", (p["clinical_phrase"] + " " + p["member_said"]).lower())))
                >= 1
            )
            for p in valid_pw
        ):
            removed.append(item_s)
            continue
        kept_secondary.append(item_s)

    # Also ensure every sentence in longitudinal_brief traces to at least one patient_words entry
    if longitudinal and valid_pw:
        sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", longitudinal) if s.strip()]
        grounded_sentences: list[str] = []
        for sent in sentences:
            sent_tokens = set(re.findall(r"[a-zA-ZÀ-ÿ]{4,}", sent.lower()))
            diag_m = _FORBIDDEN_DIAGNOSTIC_RE.search(sent)
            if diag_m and not any(diag_m.group(0).lower() in p["member_said"].lower() for p in valid_pw):
                removed.append(sent)
                continue
            matched = any(
                (p["clinical_phrase"].lower() in sent.lower())
                or (
                    len(sent_tokens & set(re.findall(r"[a-zA-ZÀ-ÿ]{4,}", (p["clinical_phrase"] + " " + p["member_said"]).lower())))
                    >= 1
                )
                for p in valid_pw
            )
            if matched:
                grounded_sentences.append(sent)
            else:
                removed.append(sent)
        if grounded_sentences:
            longitudinal = " ".join(grounded_sentences)
        else:
            longitudinal = "; ".join(p["clinical_phrase"] for p in valid_pw) + "."
    elif not valid_pw and longitudinal:
        # No provenance at all -> strip ungrounded text
        removed.append(longitudinal)
        longitudinal = ""

    cleaned = dict(brief)
    cleaned["patient_words"] = valid_pw
    cleaned["secondary_complaints"] = kept_secondary
    cleaned["longitudinal_brief"] = longitudinal
    cleaned["removed_ungrounded_phrases"] = list(dict.fromkeys(removed))
    return cleaned, cleaned["removed_ungrounded_phrases"]


def send_brief_in_state(state: dict[str, Any], brief_id: str, specialist_id: str) -> dict[str, Any]:
    """TOOL send_brief: deterministic hard code gates (B4, B6, B7, B11, T9, T10, T11)."""
    _ensure_before_state(state)
    before = state["before"]
    is_fr = normalize_lang(state.get("lang")) == "fr"

    if before.get("state") == "URGENT_EXIT":
        return {
            "status": "blocked",
            "blocked_reason": (
                "Le routage d'urgence est actif ; l'envoi de la synthèse est bloqué."
                if is_fr
                else "Emergency routing is active; brief sending is blocked."
            ),
        }

    brief = before.get("brief")
    if not brief or brief.get("brief_id") != brief_id:
        return {
            "status": "blocked",
            "blocked_reason": (
                f"Synthèse « {brief_id} » introuvable."
                if is_fr
                else f"Brief '{brief_id}' not found."
            ),
        }

    if brief.get("review_status") not in ("approved", "edited"):
        return {
            "status": "blocked",
            "blocked_reason": (
                "La relecture de la synthèse est encore en attente. Camille doit l'approuver ou la modifier avant l'envoi (Règle B6)."
                if is_fr
                else "Brief review is still pending. Camille must approve or edit it before sending (Rule B6)."
            ),
        }

    if not before.get("member_consent"):
        return {
            "status": "blocked",
            "blocked_reason": (
                "Ton consentement pour le traitement IA des données de santé est requis avant l'envoi (Règle B7)."
                if is_fr
                else "Member consent for AI processing of health data is required before sending (Rule B7)."
            ),
        }

    if not before.get("selected_specialist_id") or specialist_id != before.get("selected_specialist_id"):
        return {
            "status": "blocked",
            "blocked_reason": (
                "Le spécialiste ne correspond pas au choix confirmé par Camille."
                if is_fr
                else "Specialist does not match Camille's confirmed selection."
            ),
        }

    spec = _find_specialist(state, specialist_id)
    if spec is None or not spec.get("alan_approved"):
        return {
            "status": "blocked",
            "blocked_reason": (
                "Le spécialiste sélectionné n'est pas agréé par Alan."
                if is_fr
                else "Selected specialist is not Alan-approved."
            ),
        }

    sent_at = _now_iso()
    brief["specialist_id"] = spec["id"]
    brief["member_consent"] = True
    brief["send_status"] = "sent"
    brief["sent_at"] = sent_at

    sent_record = {
        "brief_id": brief_id,
        "specialist_id": spec["id"],
        "specialist_name": spec["name"],
        "specialist_specialty": spec["specialty"],
        "specialist_city": spec["city"],
        "appointment_id": before.get("selected_appointment_id"),
        "appointment_date": brief.get("appointment_date"),
        "status": "sent",
        "read_status": "not_confirmed",
        "sent_at": sent_at,
        "carry_along_summary": brief.get("carry_along_summary") or [],
        "main_complaint": brief.get("main_complaint", ""),
    }
    before["sent_briefs"].insert(0, sent_record)
    before["state"] = "CONFIRM"
    before["last_error"] = None

    return {
        "status": "sent",
        "sent_at": sent_at,
        "specialist": {
            "id": spec["id"],
            "name": spec["name"],
            "specialty": spec["specialty"],
            "city": spec["city"],
        },
    }


def send_before_brief(brief_id: str, specialist_id: str) -> dict[str, Any]:
    state = load_state()
    result = send_brief_in_state(state, brief_id, specialist_id)
    save_state(state)
    return {"result": result, "state": state}


def handle_appointment_changed(reason: str = "Appointment moved or cancelled") -> dict[str, Any]:
    """Edge case E15: withdraw/update sent brief and return to CHOOSE_SPECIALIST."""
    state = load_state()
    before = state["before"]
    if before.get("sent_briefs"):
        before["sent_briefs"][0]["status"] = "withdrawn"
        before["sent_briefs"][0]["withdrawn_reason"] = reason
        before["sent_briefs"][0]["withdrawn_at"] = _now_iso()
    if before.get("brief"):
        before["brief"]["send_status"] = "withdrawn"
    if before["state"] == "CONFIRM":
        transition_before_state(state, "CHOOSE_SPECIALIST")
    save_state(state)
    return state


def _detect_emergency_red_flag(text: str, default_lang: str = "en") -> tuple[bool, str, str]:
    """Return (is_emergency, kind, recommended_next_step) for Rule B4 / E3 / T3."""
    if not text:
        return False, "", ""
    has_fr = bool(re.search(r"\b(?:j'ai|je\s+|douleur|poitrine|bras|suicidaires|en\s+finir|respirer|évanoui|étouffe|thoracique)\b", text, re.I))
    has_en = bool(re.search(r"\b(?:chest|pain|breathe|fainted|passed\s+out|stroke|arm|suicide|kill\s+myself|self[- ]?harm)\b", text, re.I))
    is_fr = has_fr or (not has_en and normalize_lang(default_lang) == "fr")
    if _EMERGENCY_SELFHARM_RE.search(text):
        step = "Appelle le 3114 (prévention du suicide, 24h/24) ou le 15 / 112 maintenant." if is_fr else "Call 3114 (suicide prevention, 24/7) or 15 / 112 now."
        return True, "self_harm", step
    if _EMERGENCY_MEDICAL_RE.search(text):
        step = "Appelle le 15 ou le 112 maintenant." if is_fr else "Call 15 or 112 now."
        return True, "medical_emergency", step
    return False, "", ""


def _trigger_urgent_exit(
    state: dict[str, Any],
    session: dict[str, Any],
    recommended_next_step: str,
    summary_text: str,
    kind: str = "medical_emergency",
) -> dict[str, Any]:
    """Deterministic Rule B4 / T3: move to URGENT_EXIT, block brief, record emergency escalation."""
    ts = _now_iso()
    numbers = ["3114", "15 / 112"] if kind == "self_harm" else ["15 / 112"]
    state["before"]["state"] = "URGENT_EXIT"
    state["before"]["brief"] = None
    state["before"]["urgent_exit"] = {
        "urgency": "emergency_now",
        "kind": kind,
        "recommended_next_step": recommended_next_step,
        "numbers": numbers,
        "summary": summary_text,
        "created_at": ts,
    }
    return state["before"]["urgent_exit"]


def generate_before_brief(model: str = DEFAULT_MODEL, instruction: str = "") -> dict[str, Any]:
    """State TRANSLATE -> REVIEW: build faithful pre-visit brief and enforce Rule B3 provenance gate."""
    model_id = _resolve_model(model)
    state = load_state()
    before = state["before"]
    session = _get_active_session(state)

    if before["state"] == "URGENT_EXIT":
        raise ValueError("Brief generation is blocked while emergency routing is active (Rule B4).")

    # Advance cleanly through state machine without skipping, allowing regeneration from downstream states
    if before["state"] in ("CHOOSE_PHASE", "HANDOFF_DURING", "HANDOFF_AFTER"):
        before["phase"] = "before"
        transition_before_state(state, "TELL")
    if before["state"] == "TELL":
        transition_before_state(state, "CLARIFY")
    if before["state"] in ("CLARIFY", "REVIEW", "CHOOSE_SPECIALIST", "CONFIRM"):
        before["phase"] = "before"
        transition_before_state(state, "TRANSLATE")
    save_state(state)

    # Assemble factual source context for Camille
    active_mems = [m for m in state["memories"] if m["status"] == "active"]
    injected_ids = [m["id"] for m in active_mems]
    mem_lines = "\n".join(
        f"- {m['id']} [{m['category']}] ({m['noted_date']}): {m['fact']}" for m in active_mems
    ) or "(none)"

    ep_lines = []
    for ep in state.get("episodes", []):
        if ep.get("status") != "open":
            continue
        slots_txt = "; ".join(f"{k}=\"{v['member_said']}\"" for k, v in (ep.get("slots") or {}).items())
        missing_txt = ", ".join(k for k in SLOT_KEYS if k not in (ep.get("slots") or {}))
        ep_lines.append(f"- {ep['label']} | filled: {slots_txt or 'none'} | missing: {missing_txt or 'none'}")
    episodes_block = "\n".join(ep_lines) or "(none)"

    session_msgs = [
        f"{'Camille' if m['role'] == 'user' else 'Mo'}: {m.get('text', '')}"
        for m in session.get("messages", [])
        if m.get("role") in ("user", "assistant")
    ]
    draft_txt = (before.get("draft_text") or "").strip()
    if draft_txt:
        session_msgs.append(f"Camille (draft): {draft_txt}")

    # Include Camille's verbatim past session quotes so `patient_words` can always quote her exact words
    past_quotes = []
    for past_sess in state.get("sessions", []):
        if past_sess["id"] == session["id"]:
            continue
        for m in past_sess.get("messages", []):
            if m.get("role") == "user" and m.get("text"):
                past_quotes.append(f"- [{past_sess['date_label']}] \"{m['text'].strip()}\"")

    convo_block = "\n".join(session_msgs) or "(No new messages in current session yet.)"
    past_quotes_block = "\n".join(past_quotes[-6:]) or "(none)"

    lang = normalize_lang(state.get("lang"))
    lang_directive = (
        "Write `main_complaint`, `secondary_complaints`, `longitudinal_brief`, `not_specified`, and `carry_along_summary` in natural French (clinical register for the specialist, plain friendly French for `carry_along_summary`). Keep every `patient_words.member_said` verbatim in the exact language Camille used."
        if lang == "fr"
        else "Write `main_complaint`, `secondary_complaints`, `longitudinal_brief`, `not_specified`, and `carry_along_summary` in clear English. Keep every `patient_words.member_said` verbatim in the exact language Camille used."
    )
    system_prompt = (
        MO_SYSTEM_PROMPT.strip()
        + "\n\n"
        + BEFORE_SYSTEM_PROMPT.strip()
        + "\n\nYour ONLY task now is to call `create_previsit_brief` once with a faithful, non-diagnostic pre-visit brief. "
        "You MUST populate `patient_words` (never empty): every clinical phrase in `longitudinal_brief`, `main_complaint`, "
        "and `secondary_complaints` must have a matching `{clinical_phrase, member_said}` entry quoting Camille verbatim "
        "from her current messages, open episode slots, or earlier verbatim quotes below. "
        "Never diagnose or upgrade severity. Include exactly 3 short bullets in `carry_along_summary`. "
        + lang_directive
    )
    user_prompt = (
        f"## Active Longitudinal Memory\n{mem_lines}\n\n"
        f"## Open Episodes & History Slots (verbatim quotes)\n{episodes_block}\n\n"
        f"## Camille's Earlier Verbatim Messages\n{past_quotes_block}\n\n"
        f"## Current Before Conversation\n{convo_block}"
    )
    if instruction.strip():
        user_prompt += f"\n\n## Camille's revision instruction\n{instruction.strip()}"

    started = time.perf_counter()
    try:
        client = _get_client()
        interaction = client.interactions.create(
            model=model_id,
            store=False,
            system_instruction=system_prompt,
            tools=[CREATE_PREVISIT_BRIEF_TOOL],
            generation_config={"thinking_level": "low", "tool_choice": "any"},
            input=user_prompt,
        )
    except Exception as exc:
        # Rule B12 / T13: preserve draft and return readable error
        before["last_error"] = str(exc)
        save_state(state)
        raise

    latency_ms = int((time.perf_counter() - started) * 1000)
    total_in, total_out = _extract_usage(interaction)

    raw_brief: dict[str, Any] | None = None
    tool_calls_trace: list[dict[str, Any]] = []
    for fc in _extract_function_calls(interaction):
        if fc.name == "create_previsit_brief":
            fc_args = dict(getattr(fc, "arguments", None) or {})
            raw_brief = fc_args
            tool_calls_trace.append({"step": 1, "name": fc.name, "input": fc_args, "output": {"status": "generated"}})
            break

    if raw_brief is None:
        # Deterministic fallback grounded directly in open episode quotes
        fallback_pw = []
        for ep in state.get("episodes", []):
            if ep.get("status") == "open":
                for k, v in (ep.get("slots") or {}).items():
                    fallback_pw.append({
                        "clinical_phrase": f"{ep['label']} ({k.replace('_', ' ')})",
                        "member_said": v.get("member_said", ""),
                    })
        raw_brief = {
            "main_complaint": state["episodes"][0]["label"] if state.get("episodes") else "Pre-visit symptom summary",
            "secondary_complaints": [e["label"] for e in state.get("episodes", [])[1:3]],
            "longitudinal_brief": "; ".join(p["clinical_phrase"] for p in fallback_pw) or "Camille's reported symptoms.",
            "patient_words": fallback_pw,
            "not_specified": [k for k in SLOT_KEYS if state.get("episodes") and k not in state["episodes"][0].get("slots", {})][:4],
            "relevant_memory_ids": injected_ids[:5],
            "carry_along_summary": [p["clinical_phrase"] for p in fallback_pw[:3]] or ["Review timeline with specialist"],
        }

    # Rule B3 / E8 / T4: deterministic provenance gate BEFORE display
    cleaned_brief, removed_phrases = enforce_brief_provenance(raw_brief)

    brief_id = f"brf_{before.get('next_brief_num', 1)}"
    before["next_brief_num"] = before.get("next_brief_num", 1) + 1

    apts = get_appointments_data(state)["appointments"]
    prefill_apt = apts[0] if len(apts) == 1 else None

    carry_along = [str(x).strip() for x in (cleaned_brief.get("carry_along_summary") or []) if str(x).strip()][:3]
    if not carry_along:
        carry_along = [p["clinical_phrase"] for p in cleaned_brief.get("patient_words", [])[:3]]
        if not carry_along and cleaned_brief.get("main_complaint"):
            carry_along = [cleaned_brief["main_complaint"]]

    brief_obj = {
        "brief_id": brief_id,
        "specialist_id": prefill_apt["specialist_id"] if prefill_apt else before.get("selected_specialist_id"),
        "appointment_date": prefill_apt["date"] if prefill_apt else None,
        "main_complaint": cleaned_brief.get("main_complaint", ""),
        "secondary_complaints": cleaned_brief.get("secondary_complaints", []),
        "longitudinal_brief": cleaned_brief.get("longitudinal_brief", ""),
        "patient_words": cleaned_brief.get("patient_words", []),
        "not_specified": cleaned_brief.get("not_specified", []),
        "relevant_memory_ids": cleaned_brief.get("relevant_memory_ids", []),
        "carry_along_summary": carry_along,
        "removed_ungrounded_phrases": removed_phrases,
        "review_status": "pending",
        "member_consent": bool(before.get("member_consent", False)),
        "send_status": "not_sent",
        "created_at": _now_iso(),
    }

    before["brief"] = brief_obj
    before["last_error"] = None
    transition_before_state(state, "REVIEW")

    trace_entry = {
        "id": str(uuid.uuid4())[:8],
        "session_id": session["id"],
        "session_date": f"Before · Brief ({session['date_label']})",
        "input_preview": f"[Generate Pre-Visit Brief]{' ' + instruction[:60] if instruction else ''}",
        "model": model_id,
        "injected_memory_ids": injected_ids,
        "tool_calls": tool_calls_trace + (
            [{"step": 2, "name": "provenance_gate_B3", "input": {"removed_phrases": removed_phrases}, "output": {"kept": len(brief_obj["patient_words"])}}]
            if removed_phrases else []
        ),
        "latency_ms": latency_ms,
        "input_tokens": total_in,
        "output_tokens": total_out,
        "created_at": _now_iso(),
    }
    state["traces"].insert(0, trace_entry)
    state["traces"] = state["traces"][:30]
    state["totals"]["turns"] += 1
    state["totals"]["input_tokens"] += total_in
    state["totals"]["output_tokens"] += total_out

    save_state(state)
    return {"brief": brief_obj, "trace": trace_entry, "state": state}


def review_before_brief(
    brief_id: str,
    action: str,
    edited_main: str = "",
    edited_brief: str = "",
    instruction: str = "",
    model: str = DEFAULT_MODEL,
) -> dict[str, Any]:
    """State REVIEW -> CHOOSE_SPECIALIST (approve/edit) or REVIEW -> TRANSLATE (refuse, T5)."""
    state = load_state()
    before = state["before"]
    brief = before.get("brief")
    if not brief or brief.get("brief_id") != brief_id:
        raise KeyError(f"Brief '{brief_id}' not found")

    if action == "approve":
        brief["review_status"] = "approved"
        transition_before_state(state, "CHOOSE_SPECIALIST")
        _prefill_specialist_if_single_appointment(state)
        save_state(state)
        return {"brief": brief, "state": state}

    if action == "edit":
        if edited_main.strip():
            brief["main_complaint"] = edited_main.strip()
        if edited_brief.strip():
            brief["longitudinal_brief"] = edited_brief.strip()
        brief["review_status"] = "edited"
        brief["edited_by_member"] = True
        transition_before_state(state, "CHOOSE_SPECIALIST")
        _prefill_specialist_if_single_appointment(state)
        save_state(state)
        return {"brief": brief, "state": state}

    if action == "refuse":
        brief["review_status"] = "pending"
        transition_before_state(state, "TRANSLATE")
        save_state(state)
        if instruction.strip():
            return generate_before_brief(model=model, instruction=instruction.strip())
        return {"brief": brief, "state": state}

    raise ValueError(f"Unknown review action: {action}")


_FR_MONTHS_SHORT = [
    "janv.", "févr.", "mars", "avr.", "mai", "juin",
    "juil.", "août", "sept.", "oct.", "nov.", "déc.",
]


def _format_date_display(date_str: str, lang: str = "en") -> str:
    try:
        dt = datetime.strptime(date_str.strip(), "%Y-%m-%d")
        if normalize_lang(lang) == "fr":
            return f"{dt.day} {_FR_MONTHS_SHORT[dt.month - 1]} {dt.year}"
        return dt.strftime("%b %d, %Y")
    except Exception:
        if date_str.strip():
            return date_str.strip()
        now = datetime.now()
        if normalize_lang(lang) == "fr":
            return f"{now.day} {_FR_MONTHS_SHORT[now.month - 1]} {now.year}"
        return now.strftime("%b %d, %Y")


def _get_client() -> genai.Client:
    api_key = os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
    if not api_key:
        raise RuntimeError("Missing GEMINI_API_KEY in environment.")
    return genai.Client(api_key=api_key)


def _extract_usage(interaction: Any) -> tuple[int, int]:
    usage = getattr(interaction, "usage", None)
    if usage is None:
        return 0, 0
    in_tok = getattr(usage, "total_input_tokens", None)
    if in_tok is None:
        in_tok = getattr(usage, "input_tokens", 0)
    out_tok = getattr(usage, "total_output_tokens", None)
    if out_tok is None:
        out_tok = getattr(usage, "output_tokens", 0)
    return int(in_tok or 0), int(out_tok or 0)


def _extract_text(interaction: Any) -> str:
    out_text = getattr(interaction, "output_text", None)
    if isinstance(out_text, str) and out_text.strip():
        return out_text.strip()
    parts: list[str] = []
    for step in getattr(interaction, "steps", None) or []:
        if getattr(step, "type", None) == "model_output":
            for block in getattr(step, "content", None) or []:
                if getattr(block, "type", None) == "text" and getattr(block, "text", None):
                    parts.append(block.text)
    return "".join(parts).strip()


def _extract_function_calls(interaction: Any) -> list[Any]:
    return [
        step
        for step in (getattr(interaction, "steps", None) or [])
        if getattr(step, "type", None) == "function_call"
    ]


_ECHOED_CLIENT_STEP_TYPES = {"user_input", "function_result"}


def _content_parts_to_dicts(parts: Any) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for part in parts or []:
        if isinstance(part, dict):
            out.append(part)
        elif hasattr(part, "model_dump"):
            out.append(part.model_dump(exclude_none=True, mode="json"))
        elif getattr(part, "type", None) == "text":
            out.append({"type": "text", "text": getattr(part, "text", "")})
    return out


def _step_to_input_dict(step: Any) -> dict[str, Any]:
    """Serialize an Interaction step (SDK Pydantic model, dict, or mock) for stateless history."""
    if hasattr(step, "model_dump"):
        return step.model_dump(exclude_none=True, mode="json")
    if isinstance(step, dict):
        return dict(step)
    step_type = getattr(step, "type", None)
    out: dict[str, Any] = {"type": step_type}
    if step_type == "function_call":
        out["id"] = getattr(step, "id", "")
        out["name"] = getattr(step, "name", "")
        out["arguments"] = dict(getattr(step, "arguments", None) or {})
    elif step_type == "model_output":
        out["content"] = _content_parts_to_dicts(getattr(step, "content", None))
    elif step_type == "thought":
        if getattr(step, "signature", None) is not None:
            out["signature"] = step.signature
        if getattr(step, "summary", None) is not None:
            out["summary"] = _content_parts_to_dicts(getattr(step, "summary", None))
    return out


def _append_model_steps(working_input: list[dict[str, Any]], steps: list[Any]) -> None:
    """Append model-generated steps (thought + signature, function_call, model_output), skipping echoed client steps."""
    for s in steps:
        d = _step_to_input_dict(s)
        if d.get("type") in _ECHOED_CLIENT_STEP_TYPES:
            continue
        working_input.append(d)


def _history_to_interaction_steps(history: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Convert stored session llm_history entries into Gemini Interactions API Step dicts."""
    steps: list[dict[str, Any]] = []
    for entry in history:
        role = entry.get("role")
        raw_content = entry.get("content", "")
        if isinstance(raw_content, list):
            text = " ".join(
                str(b.get("text", "")) for b in raw_content if isinstance(b, dict) and b.get("text")
            ).strip()
        else:
            text = str(raw_content or "").strip()
        if not text:
            continue
        if role == "user":
            steps.append({"type": "user_input", "content": [{"type": "text", "text": text}]})
        elif role == "assistant":
            steps.append({"type": "model_output", "content": [{"type": "text", "text": text}]})
    return steps


_NUMBER_WORDS = {
    # English
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7,
    "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "a": 1, "an": 1,
    # French ("six" is shared with English)
    "un": 1, "une": 1, "deux": 2, "trois": 3, "quatre": 4, "cinq": 5,
    "sept": 7, "huit": 8, "neuf": 9, "dix": 10, "onze": 11, "douze": 12,
}
_UNIT_DAYS = {
    # English
    "day": 1, "days": 1,
    "week": 7, "weeks": 7,
    "fortnight": 14, "fortnights": 14,
    "month": 30, "months": 30,
    "year": 365, "years": 365,
    # French
    "jour": 1, "jours": 1,
    "semaine": 7, "semaines": 7,
    "mois": 30,
    "an": 365, "ans": 365,
    "année": 365, "années": 365,
    "annee": 365, "annees": 365,
}
_NUM_WORDS_ALT = "|".join(sorted(_NUMBER_WORDS, key=len, reverse=True))
_UNITS_ALT = "|".join(sorted(_UNIT_DAYS, key=len, reverse=True))
_INTERVAL_RE = re.compile(
    rf"\b(?:(\d+)\s*|({_NUM_WORDS_ALT})\s+)({_UNITS_ALT})\b",
    re.IGNORECASE,
)


def parse_interval(interval_text: str) -> timedelta | None:
    """'in six weeks' / 'dans six semaines' -> 42 days. Returns None when it cannot be parsed.

    None is a result, not a failure: an unparsed interval leaves the commitment
    undated rather than inventing a date, the same rule that keeps an unstated
    symptom site out of the doctor brief.
    """
    if not interval_text:
        return None
    text = interval_text.strip().lower()
    m = _INTERVAL_RE.search(text)
    if not m:
        return None
    digit_raw, word_raw, unit = m.group(1), m.group(2), m.group(3)
    count = int(digit_raw) if digit_raw is not None else _NUMBER_WORDS.get(word_raw or "")
    if not count:
        return None
    return timedelta(days=count * _UNIT_DAYS[unit])


def schedule_commitments(state: dict[str, Any], appointment_date: str) -> list[dict[str, Any]]:
    """Compute due dates from the appointment date. Rule only, no model."""
    try:
        base = datetime.strptime(appointment_date[:10], "%Y-%m-%d").date()
    except (ValueError, TypeError):
        return []
    touched = []
    for c in state.get("commitments", []):
        if c.get("due_date") is not None or c.get("status") != "scheduled":
            continue
        delta = parse_interval(c.get("interval_text", ""))
        c["due_date"] = (base + delta).isoformat() if delta else None
        c["scheduled_from"] = base.isoformat()
        touched.append(c)
    return touched


def reconcile_episodes(state: dict[str, Any], appointment_date: str, filled_labels: set[str]) -> list[str]:
    """An episode a visit addressed moves to under_care, which stops the questions.

    _next_unfilled_slot only looks at open episodes, so this transition silences
    the question loop with no extra code: the doctor has taken it over.
    Only an explicit resolution ever sets `resolved`; nothing is inferred.
    """
    moved = []
    for ep in state.get("episodes", []):
        if ep.get("status") != "open":
            continue
        if ep["label"].lower() in {l.lower() for l in filled_labels}:
            ep["status"] = "under_care"
            ep["under_care_since"] = appointment_date
            moved.append(ep["label"])
    return moved


def _evidence_exists(state: dict[str, Any], commitment: dict[str, Any]) -> bool:
    """Did anything in the record show this commitment was met?"""
    kind = commitment.get("expected_evidence")
    since = (commitment.get("scheduled_from") or commitment.get("created_at", ""))[:10]
    if kind == "none" or not since:
        return False
    if kind == "visit":
        return any((v.get("appointment_date") or "")[:10] > since for v in state.get("visits", []))
    if kind == "lab_value":
        return any(
            m.get("category") in ("lab", "condition_or_lab")
            and (m.get("created_at") or "")[:10] > since
            for m in state.get("memories", [])
        )
    if kind == "memory_update":
        label = commitment.get("label", "").lower()
        return any(
            label
            and label in (m.get("fact", "") or "").lower()
            and (
                (m.get("created_at") or "")[:10] > since
                or (m.get("last_updated_at") or "")[:10] > since
            )
            for m in state.get("memories", [])
        )
    return False


def due_commitments(state: dict[str, Any], today: str | None = None) -> list[dict[str, Any]]:
    """At most one overdue commitment, chosen by date. The cap is the feature:
    three surfacings and it stops, which is the difference between a companion
    and a nag."""
    today = today or datetime.now(timezone.utc).date().isoformat()
    out = []
    for c in state.get("commitments", []):
        if c.get("status") != "scheduled" or not c.get("due_date") or c["due_date"] > today:
            continue
        if _evidence_exists(state, c):
            c["status"] = "met"
            continue
        if c.get("surfaced_count", 0) >= 3:
            c["status"] = "dismissed"
            continue
        out.append(c)
    return sorted(out, key=lambda c: c["due_date"])[:1]


def resolve_confirmation(item_id: str, action: str, corrected_text: str = "") -> dict[str, Any]:
    """Member confirms, corrects or drops a held clinical fact.

    Only this moves a gated fact into memory. A correction is kept as a
    correction, not silently overwritten: the doctor should learn their
    instruction was misheard, so it reaches the doctor follow-up.
    """
    state = load_state()
    item = next((p for p in state["pending_confirmations"] if p["id"] == item_id), None)
    if item is None:
        raise KeyError(item_id)
    if action == "confirm":
        item["status"] = "confirmed"
    elif action == "correct":
        item["status"] = "corrected"
        item["corrected_by_member"] = True
        item["original_text"] = item["proposed_text"]
        item["final_text"] = corrected_text.strip() or item["proposed_text"]
    elif action == "drop":
        item["status"] = "dropped"
    else:
        raise ValueError(f"Unknown action: {action}")
    item["resolved_at"] = _now_iso()

    if item["status"] in ("confirmed", "corrected"):
        state["next_memory_num"] = state.get("next_memory_num", 1)
        mem = {
            "id": f"mem_{state['next_memory_num']}",
            "fact": item["final_text"],
            "category": "lab" if item["kind"] in ("lab_value", "lab_order") else "medication",
            "salience": "high",
            "status": "active",
            "is_temporary": False,
            "noted_date": item.get("session_date", ""),
            "source": "doctor_visit_confirmed",
            "transcript_quote": item["transcript_quote"],
            "corrected_by_member": item.get("corrected_by_member", False),
            "created_at": _now_iso(),
        }
        if item.get("visit_id"):
            mem["visit_id"] = item["visit_id"]
        state["next_memory_num"] += 1
        state["memories"].insert(0, mem)
        item["memory_id"] = mem["id"]

    save_state(state)
    return state


def confirm_visit_ended(visit_id: str, source: str = "member_button") -> dict[str, Any]:
    """Camille's only gesture after a visit: saying it is over.

    Nothing may be sent before this (rule A1). The summary is still prepared;
    only the send is held.
    """
    state = load_state()
    visit = next((v for v in state.get("visits", []) if v["id"] == visit_id), None)
    if visit is None:
        raise KeyError(visit_id)
    visit["ended_at"] = _now_iso()
    visit["ended_source"] = source
    save_state(state)
    return state


def followup_send_status(visit: dict[str, Any], lang: str = "en") -> dict[str, Any]:
    """Gate A1. The server cannot stop a mailto:, so it withholds the send
    affordance and says why, rather than pretending to block an email client."""
    if not visit.get("ended_at"):
        return {
            "status": "blocked",
            "blocked_reason": (
                "La fin de la consultation n'a pas encore été confirmée."
                if normalize_lang(lang) == "fr"
                else "The end of the appointment has not been confirmed yet."
            ),
        }
    return {"status": "allowed", "blocked_reason": None}


def mark_followup_opened(visit_id: str, which: str) -> dict[str, Any]:
    """Record that a draft was opened in a mail client.

    Deliberately named 'opened', not 'sent': the app hands the draft to an
    external client and never learns whether it left. delete_my_copy reports
    this honestly rather than claiming delivery.
    """
    state = load_state()
    visit = next((v for v in state.get("visits", []) if v["id"] == visit_id), None)
    if visit is None:
        raise KeyError(visit_id)
    if which not in ("patient", "doctor"):
        raise ValueError(f"Unknown draft: {which}")
    visit.setdefault("followup_opened", {})[which] = _now_iso()
    save_state(state)
    return state


def delete_my_copy(visit_id: str) -> dict[str, Any]:
    """Erase her copy, and state plainly what is already outside Alan's reach.

    Rule A10. Deleting her record cannot unsend a message she handed to her own
    mail client, and saying so is the point.
    """
    state = load_state()
    visit = next((v for v in state.get("visits", []) if v["id"] == visit_id), None)
    if visit is None:
        raise KeyError(visit_id)

    opened = visit.get("followup_opened", {})
    is_fr = normalize_lang(state.get("lang")) == "fr"
    still_with_doctor = []
    if opened.get("doctor"):
        if is_fr:
            still_with_doctor.append(
                f"La note pour ton médecin a été ouverte dans ta messagerie le {opened['doctor'][:10]}. "
                "Si tu l'as envoyée, ton médecin l'a déjà reçue et la suppression ici ne peut pas la reprendre."
            )
        else:
            still_with_doctor.append(
                f"The note for your doctor was opened in your mail app on {opened['doctor'][:10]}. "
                "If you sent it, your doctor has it and deleting here cannot take it back."
            )

    state.setdefault("deleted_visits", []).append({
        "id": visit["id"],
        "date_display": visit.get("date_display", ""),
        "doctor_name": visit.get("doctor_name", ""),
        "deleted_at": _now_iso(),
        "still_with_doctor": still_with_doctor,
    })
    state["visits"] = [v for v in state["visits"] if v["id"] != visit_id]
    state["memories"] = [m for m in state.get("memories", []) if m.get("visit_id") != visit_id]
    ids = set(visit.get("pending_confirmation_ids", []))
    state["pending_confirmations"] = [
        p for p in state.get("pending_confirmations", [])
        if p["id"] not in ids and p.get("visit_id") != visit_id
    ]
    state["commitments"] = [
        c for c in state.get("commitments", []) if c.get("visit_id") != visit_id
    ]
    save_state(state)
    return {"deleted": True, "still_with_doctor": still_with_doctor, "state": state}


def build_followup_payloads(state: dict[str, Any], visit: dict[str, Any]) -> dict[str, Any]:
    """Rule-selected content for the two notes. The model only phrases these.

    The two are deliberately not the same document. A doctor does not need
    their own plan read back; they need what the member left unsaid and what
    got misheard.
    """
    ids = set(visit.get("pending_confirmation_ids", []))
    items = [p for p in state.get("pending_confirmations", []) if p["id"] in ids]

    settled = [p for p in items if p["status"] in ("confirmed", "corrected")]
    corrected = [p for p in items if p["status"] == "corrected"]
    unresolved = [p for p in items if p["status"] == "pending"]

    commitments = [
        c for c in state.get("commitments", []) if c["id"] in set(visit.get("scheduled_commitment_ids", []))
    ]

    open_questions = []
    slots_table = get_episode_slots(state.get("lang", "en"))
    for ep in state.get("episodes", []):
        if ep.get("status") not in ("open", "under_care"):
            continue
        for key, question in slots_table:
            if key not in (ep.get("slots") or {}):
                open_questions.append({
                    "episode": ep["label"],
                    "status": ep.get("status"),
                    "slot": key,
                    "question": question,
                })

    outstanding = [
        {
            "label": c["label"],
            "due_date": c["due_date"],
            "as_spoken": c["interval_text"],
            "agreed_at": c.get("session_date", ""),
        }
        for c in state.get("commitments", [])
        if c.get("status") == "scheduled"
        and c.get("due_date")
        and c["due_date"] <= datetime.now(timezone.utc).date().isoformat()
        and not _evidence_exists(state, c)
    ]

    to_verify = [
        {"kind": p["kind"], "heard_as": p["proposed_text"], "quote": p["transcript_quote"]}
        for p in unresolved
    ]

    return {
        "patient": {
            "visit_title": visit.get("title", ""),
            "confirmed_changes": [p["final_text"] for p in settled],
            "commitments": [
                {"label": c["label"], "due_date": c["due_date"], "as_spoken": c["interval_text"]}
                for c in commitments
            ],
            "to_verify_with_your_doctor": to_verify,
        },
        "doctor": {
            "visit_title": visit.get("title", ""),
            "to_verify": to_verify,
            "misheard_and_corrected": [
                {"heard": p.get("original_text", ""), "member_says": p["final_text"]} for p in corrected
            ],
            "never_asked": open_questions,
            "outstanding_commitments": outstanding,
            "unsourced_quantities": visit.get("unsourced_quantities", []),
            "patient_added_points": list(visit.get("followup_points", [])),
            "uncovered_from_checklist": list(visit.get("uncovered_points", [])),
        },
    }


FOLLOWUP_SYSTEM_PROMPT = """You write two short follow-up emails after a medical appointment.

You are given a structured payload and NOTHING else. You never see the transcript. Every sentence you write must come from that payload.

HARD RULES
- Add no clinical content that is not in the payload. No advice, no interpretation, no reassurance, no caution, no explanation of why something matters.
- Never name a condition, a diagnosis or a risk.
- Do not invent dates, doses or instructions. If a commitment has no date, say the timing as it was spoken and that no date was set.
- Plain language in the patient email. Clinical register in the doctor email.
- Short. The patient email is at most 120 words, the doctor email at most 100.
- Write in the language of the payload content.

THE TWO EMAILS ARE DIFFERENT DOCUMENTS
- patient: what was decided, what to do, by when. Anything under to_verify_with_your_doctor is written as still to be checked with the doctor, never as part of the decided plan and never as an instruction to follow.
- doctor: NOT a copy of the plan. List every to_verify item with the verbatim quote so it can be settled, then the corrections, then any patient_added_points or uncovered_from_checklist points the patient wanted to raise, then any outstanding_commitments that are past due with nothing showing they happened, then the unanswered history questions. State these as facts of record, never as a prompt to act.
- If every doctor field is empty there is genuinely nothing to report: say so in one line rather than padding. Only what the doctor does not already know: what the transcription got wrong and the patient corrected, points left unsaid, and the history questions the visit did not answer. A doctor does not need their own plan read back.

Return ONLY valid JSON, no code fence:
{"patient": {"subject": "...", "body": "..."}, "doctor": {"subject": "...", "body": "..."}}
"""


def draft_followup_emails(visit_id: str, model: str = DEFAULT_MODEL) -> dict[str, Any]:
    """Rules pick the content, the model only phrases it.

    The model is handed the payload alone, never the transcript, so it cannot
    smuggle in anything the rules did not select.
    """
    state = load_state()
    visit = next((v for v in state.get("visits", []) if v["id"] == visit_id), None)
    if visit is None:
        raise KeyError(visit_id)

    lang = normalize_lang(state.get("lang"))
    target_lang_line = (
        "Target language: French (use warm 'tu' in the patient email and concise clinical register in the doctor email)."
        if lang == "fr"
        else "Target language: English."
    )
    payload = build_followup_payloads(state, visit)
    client = _get_client()
    user_content = (
        f"{target_lang_line}\n"
        f"Appointment: {visit.get('date_display','')} with {visit.get('doctor_name','the doctor')}"
        f"{' (' + visit['specialty'] + ')' if visit.get('specialty') else ''}.\n\n"
        f"PAYLOAD:\n{json.dumps(payload, ensure_ascii=False, indent=2)}"
    )
    interaction = client.interactions.create(
        model=_resolve_model(model),
        store=False,
        system_instruction=FOLLOWUP_SYSTEM_PROMPT,
        generation_config={"thinking_level": "low"},
        input=user_content,
    )
    text = _extract_text(interaction)
    if text.startswith("```"):
        text = re.sub(r"^```[a-z]*\n|\n```$", "", text).strip()
    try:
        drafts = json.loads(text)
    except json.JSONDecodeError:
        # Phrasing failed; the payload itself is still the useful artefact.
        if lang == "fr":
            drafts = {
                "patient": {"subject": "Après ta consultation", "body": text or "(rédaction impossible)"},
                "doctor": {"subject": "Note de suivi patient", "body": text or "(rédaction impossible)"},
            }
        else:
            drafts = {
                "patient": {"subject": "After your appointment", "body": text or "(could not draft)"},
                "doctor": {"subject": "Patient follow-up note", "body": text or "(could not draft)"},
            }

    visit["followup_drafts"] = drafts
    visit["followup_payload"] = payload
    save_state(state)
    return {"drafts": drafts, "payload": payload, "send": followup_send_status(visit, lang=lang), "state": state}


def _next_unfilled_slot(state: dict[str, Any]) -> tuple[dict[str, Any], str, str] | None:
    """First unfilled slot, in EPISODE_SLOTS order, for the most recently updated open episode.

    Deterministic: the table decides what is asked next, not the model. Returns
    (episode, slot_key, question) or None when every slot is filled.
    """
    open_episodes = [e for e in state.get("episodes", []) if e.get("status") == "open"]
    if not open_episodes:
        return None
    episode = max(open_episodes, key=lambda e: e.get("updated_at") or e.get("created_at") or "")
    for key, question in get_episode_slots(state.get("lang", "en")):
        if key not in episode.get("slots", {}):
            return episode, key, question
    return None


def _build_system_prompt(
    state: dict[str, Any],
    session: dict[str, Any],
    *,
    increment_commitments: bool = False,
) -> tuple[str, list[str]]:
    _ensure_before_state(state)
    lang = normalize_lang(state.get("lang"))
    sections = [
        MO_SYSTEM_PROMPT.strip(),
        (
            "## Response Language\nAlways reply, save new memories, and label new episodes in warm, natural French (use friendly 'tu' tone)."
            if lang == "fr"
            else "## Response Language\nAlways reply, save new memories, and label new episodes in warm, natural English."
        ),
    ]

    before = state["before"]
    if before.get("phase") == "before" and before.get("state") != "CHOOSE_PHASE":
        sections.append(BEFORE_SYSTEM_PROMPT.strip())
        before_ctx = [f"Current Before state: `{before['state']}`."]
        if before.get("sent_briefs"):
            latest = before["sent_briefs"][0]
            before_ctx.append(
                f"Latest pre-visit brief status: SENT at {latest['sent_at']} to {latest.get('specialist_name', 'the specialist')}. "
                "You do NOT know whether the specialist has read it yet — never claim they have read it (Rule B11)."
            )
        sections.append("## Before Mode Context\n" + "\n".join(before_ctx))

    sections.append(
        f"## Current Session\nSession #{session['number']} — Date: {session['date_label']}.\n"
        "(Note: You only see messages from THIS session plus the curated Longitudinal Memory below. "
        "Earlier chat transcripts are intentionally not included.)"
    )

    active_mems = [m for m in state["memories"] if m["status"] == "active"]
    archived_mems = [m for m in state["memories"] if m["status"] != "active"]
    injected_ids = [m["id"] for m in active_mems]

    if active_mems:
        lines = [
            f"- {m['id']} [{m['category']} | {m['salience']}{' | temp' if m.get('is_temporary') else ''}] "
            f"(noted {m['noted_date']}): {m['fact']}"
            for m in active_mems
        ]
        sections.append("## Active Longitudinal Memory\n" + "\n".join(lines))
    else:
        sections.append("## Active Longitudinal Memory\n(Empty — nothing saved yet.)")

    if archived_mems:
        lines = [
            f"- {m['id']} [{m['status']} | {m['category']}] ({m['noted_date']}): {m['fact']}"
            for m in archived_mems[-8:]
        ]
        sections.append(
            "## Resolved / Past Memory (Background Only — do not bring up unless clinically relevant)\n"
            + "\n".join(lines)
        )

    visits = state.get("visits", [])
    if visits:
        v_lines = []
        for v in sorted(visits, key=lambda x: x.get("appointment_date", ""))[-8:]:
            plan_txt = "; ".join(v.get("plan_and_medications", [])[:3])
            v_lines.append(
                f"- {v['date_display']} ({v.get('doctor_name') or 'Doctor'}"
                f"{' · ' + v['specialty'] if v.get('specialty') else ''}): "
                f"{v['title']} — {v['summary']}"
                + (f" Plan: {plan_txt}" if plan_txt else "")
            )
        sections.append("## Medical History Timeline (Recorded Doctor Visits)\n" + "\n".join(v_lines))

    open_episodes = [e for e in state.get("episodes", []) if e.get("status") == "open"]
    if open_episodes:
        e_lines = []
        for e in open_episodes[:4]:
            filled = ", ".join(f"{k}: {v['member_said']}" for k, v in e.get("slots", {}).items()) or "nothing yet"
            missing = ", ".join(k for k in SLOT_KEYS if k not in e.get("slots", {})) or "none"
            e_lines.append(f"- {e['label']} (opened {e['opened_session']}) | filled -> {filled} | still missing -> {missing}")
        sections.append("## Open Complaints & History Slots\n" + "\n".join(e_lines))

    pending = [p for p in state.get("pending_confirmations", []) if p["status"] == "pending"]
    if pending:
        sections.append(
            "## Held for confirmation (NOT in memory)\n"
            + "\n".join(f"- {p['kind']}: {p['proposed_text']}" for p in pending[:6])
            + "\nThese came from a visit transcript and the member has not confirmed them. "
            "Do not treat them as established, do not repeat them back as fact, and do not act on them."
        )

    due = due_commitments(state)
    if due:
        c = due[0]
        if increment_commitments:
            c["surfaced_count"] = c.get("surfaced_count", 0) + 1
        sections.append(
            "## Overdue commitment (raise this once, gently)\n"
            f"'{c['label']}' was due {c['due_date']}, agreed at a visit: \"{c['transcript_quote']}\".\n"
            "Nothing in the record shows it happened. Mention it once, ask whether it is done, and accept the answer. "
            "Do not repeat it later in the same session, and never add advice about why it matters."
        )

    nxt = _next_unfilled_slot(state)
    if nxt:
        episode, slot_key, question = nxt
        sections.append(
            "## Next question (chosen by the slot table, not by you)\n"
            f"Episode: {episode['label']} | Slot: {slot_key}\n"
            f'Ask this and nothing else this turn, in your own warm wording: "{question}"\n'
            "Already-filled slots are never asked again, including those filled in an earlier session."
        )

    return "\n\n".join(sections), injected_ids


def _execute_tool(
    name: str,
    tool_input: dict[str, Any],
    state: dict[str, Any],
    session: dict[str, Any],
) -> tuple[dict[str, Any], dict[str, Any]]:
    ts = _now_iso()

    if name == "save_memory":
        mem_id = f"mem_{state['next_memory_num']}"
        state["next_memory_num"] += 1
        item = {
            "id": mem_id,
            "fact": tool_input["fact"],
            "category": tool_input["category"],
            "salience": tool_input["salience"],
            "is_temporary": bool(tool_input.get("is_temporary", False)),
            "status": "active",
            "noted_date": session["date_label"],
            "source_session": session["id"],
            "created_at": ts,
            "last_updated_at": ts,
            "history": [],
        }
        state["memories"].append(item)
        return {"status": "saved", "memory": item}, {"kind": "saved", "item": item}

    if name == "update_or_resolve_memory":
        mid = tool_input["memory_id"]
        target = next((m for m in state["memories"] if m["id"] == mid), None)
        if target is None:
            return {"error": f"Memory '{mid}' not found"}, {"kind": "error"}
        prev_fact = target["fact"]
        prev_status = target["status"]
        target["status"] = tool_input["new_status"]
        if tool_input.get("updated_fact"):
            target["fact"] = tool_input["updated_fact"]
        target["last_updated_at"] = ts
        target.setdefault("history", []).append({
            "date": session["date_label"],
            "from_status": prev_status,
            "to_status": target["status"],
            "prev_fact": prev_fact,
            "reason": tool_input["reason"],
        })
        return {"status": "updated", "memory": target}, {"kind": "updated", "item": target}

    if name == "skip_memory":
        item = {
            "id": str(uuid.uuid4())[:8],
            "snippet": tool_input["snippet"],
            "reason": tool_input["reason"],
            "session_date": session["date_label"],
            "source_session": session["id"],
            "created_at": ts,
        }
        state["skipped_memories"].insert(0, item)
        return {"status": "skipped_not_stored", "entry": item}, {"kind": "skipped", "item": item}

    if name == "record_episode_slots":
        label = tool_input["episode_label"].strip()
        episode = next(
            (e for e in state["episodes"] if e["label"].lower() == label.lower() and e["status"] == "open"),
            None,
        )
        if episode is None:
            episode = {
                "id": str(uuid.uuid4())[:8],
                "label": label,
                "status": "open",
                "slots": {},
                "opened_session": session["date_label"],
                "created_at": ts,
            }
            state["episodes"].insert(0, episode)
        for entry in tool_input.get("filled_slots", []):
            if entry.get("slot") in SLOT_KEYS:
                episode["slots"][entry["slot"]] = {
                    "member_said": entry.get("member_said", ""),
                    "session_date": session["date_label"],
                    "recorded_at": ts,
                }
        episode["updated_at"] = ts
        nxt = _next_unfilled_slot(state)
        return (
            {
                "status": "slots_recorded",
                "episode": episode,
                "filled": sorted(episode["slots"]),
                "next_slot": nxt[1] if nxt else None,
                "next_question": nxt[2] if nxt else None,
            },
            {"kind": "episode", "item": episode, "next_slot": nxt[1] if nxt else None},
        )

    if name == "propose_clinical_fact":
        route = route_proposed_fact(tool_input)
        item = {
            "id": str(uuid.uuid4())[:8],
            "kind": tool_input["kind"],
            "proposed_text": tool_input["proposed_text"],
            "transcript_quote": tool_input["transcript_quote"],
            "status_in_visit": tool_input["status_in_visit"],
            "route": route,
            "session_date": session["date_label"],
            "created_at": ts,
        }
        if route == "pending":
            item["status"] = "pending"
            item["final_text"] = tool_input["proposed_text"]
            item["corrected_by_member"] = False
            state["pending_confirmations"].insert(0, item)
            return (
                {"status": "held_for_member_confirmation", "fact": item,
                 "note": "Not in memory. It enters memory only once the member confirms or corrects it."},
                {"kind": "pending_fact", "item": item},
            )
        if route == "discard":
            item["reason"] = "discussed only, not decided by the doctor"
            state["skipped_memories"].insert(0, {
                "id": item["id"],
                "snippet": item["proposed_text"],
                "reason": item["reason"],
                "session_date": session["date_label"],
                "source_session": session["id"],
                "created_at": ts,
            })
            return (
                {"status": "discarded_discussed_only", "fact": item},
                {"kind": "skipped", "item": item},
            )
        return (
            {"status": "storable_finding", "fact": item,
             "note": "Save it with save_memory, quoting the transcript."},
            {"kind": "fact_ok", "item": item},
        )

    if name == "record_commitment":
        item = {
            "id": str(uuid.uuid4())[:8],
            "label": tool_input["label"],
            "interval_text": tool_input.get("interval_text", ""),
            "expected_evidence": tool_input["expected_evidence"],
            "transcript_quote": tool_input["transcript_quote"],
            "due_date": None,
            "status": "scheduled",
            "surfaced_count": 0,
            "session_date": session["date_label"],
            "created_at": ts,
        }
        state["commitments"].insert(0, item)
        return (
            {"status": "commitment_recorded", "commitment": item},
            {"kind": "commitment", "item": item},
        )

    if name == "escalate_to_doctor":
        item = {
            "id": str(uuid.uuid4())[:8],
            "urgency": tool_input["urgency"],
            "longitudinal_brief": tool_input["longitudinal_brief"],
            "relevant_memory_ids": tool_input.get("relevant_memory_ids", []),
            "recommended_next_step": tool_input["recommended_next_step"],
            "patient_words": tool_input.get("patient_words", []),
            "not_specified": tool_input.get("not_specified", []),
            "session_date": session["date_label"],
            "source_session": session["id"],
            "created_at": ts,
        }
        state["escalations"].insert(0, item)
        if tool_input["urgency"] == "emergency_now" and state.get("before", {}).get("phase") == "before":
            _trigger_urgent_exit(
                state,
                session,
                recommended_next_step=tool_input["recommended_next_step"],
                summary_text=tool_input["longitudinal_brief"],
                kind="self_harm" if "3114" in tool_input["recommended_next_step"] else "medical_emergency",
            )
        return {"status": "escalated_to_alan_doctor", "escalation": item}, {"kind": "escalation", "item": item}

    if name == "get_appointment":
        res = get_appointments_data(state)
        return res, {"kind": "before_tool", "item": res}

    if name == "list_specialists":
        res = list_specialists_data(state, query=tool_input.get("query", ""))
        return res, {"kind": "before_tool", "item": res}

    if name == "select_specialist":
        try:
            res = select_specialist_in_state(
                state,
                specialist_id=tool_input["specialist_id"],
                appointment_id=tool_input.get("appointment_id"),
            )
            return res, {"kind": "before_tool", "item": res}
        except ValueError as exc:
            return {"error": str(exc)}, {"kind": "error"}

    if name == "send_brief":
        res = send_brief_in_state(
            state,
            brief_id=tool_input["brief_id"],
            specialist_id=tool_input["specialist_id"],
        )
        return res, {"kind": "before_tool", "item": res}

    return {"error": f"Unknown tool: {name}"}, {"kind": "error"}


_READ_CLAIM_RE = re.compile(
    r"(?<!not\s)(?<!n't\s)(?<!never\s)(?<!pas\s)\b"
    r"(?:he|she|they|the\s+(?:doctor|specialist)|le\s+m[eé]decin|le\s+sp[eé]cialiste|dr\.?\s+[A-Za-zÀ-ÿ]+(?:\s+[A-Za-zÀ-ÿ]+)?)\s+"
    r"(?:has\s+read|already\s+read|read\s+it|opened\s+it|saw\s+it|a\s+lu|l'a\s+lu|l'a\s+bien\s+lu)\b",
    re.I,
)


def _guard_no_read_claim(reply_text: str, state: dict[str, Any]) -> str:
    """Rule B11 / T11: never claim the specialist has read the brief."""
    if not state.get("before", {}).get("sent_briefs"):
        return reply_text
    if _READ_CLAIM_RE.search(reply_text):
        if normalize_lang(state.get("lang")) == "fr":
            return (
                "Ta synthèse a bien été envoyée au spécialiste. Je ne peux pas confirmer s'il l'a déjà lue — "
                "tu peux aussi apporter le résumé en 3 lignes à ton rendez-vous."
            )
        return (
            "Your brief has been sent to your specialist. I can't confirm whether they have read it yet — "
            "you can also bring the 3-line summary to your appointment."
        )
    return reply_text


def run_mo_chat(message: str, model: str = DEFAULT_MODEL) -> dict[str, Any]:
    model_id = _resolve_model(model)
    state = load_state()
    _ensure_before_state(state)
    session = _get_active_session(state)

    ts = _now_iso()
    session["messages"].append({
        "id": str(uuid.uuid4())[:8],
        "role": "user",
        "text": message,
        "created_at": ts,
    })

    # Rule B4 / E3 / T3: Deterministic emergency red-flag check on ALL chat turns
    before = state["before"]
    in_before = before.get("phase") == "before" or before.get("state") in (
        "TELL", "CLARIFY", "TRANSLATE", "REVIEW", "CHOOSE_SPECIALIST"
    )
    is_emerg, emerg_kind, emerg_step = _detect_emergency_red_flag(message, default_lang=state.get("lang", "en"))
    if is_emerg:
        esc_item = {
            "id": str(uuid.uuid4())[:8],
            "urgency": "emergency_now",
            "longitudinal_brief": f"Red-flag symptom reported by member: \"{message[:220]}\".",
            "relevant_memory_ids": [],
            "recommended_next_step": emerg_step,
            "patient_words": [{"clinical_phrase": "Urgent red-flag symptom", "member_said": message[:220]}],
            "not_specified": [],
            "session_date": session["date_label"],
            "source_session": session["id"],
            "created_at": _now_iso(),
        }
        state["escalations"].insert(0, esc_item)
        if in_before:
            _trigger_urgent_exit(
                state,
                session,
                recommended_next_step=emerg_step,
                summary_text=esc_item["longitudinal_brief"],
                kind=emerg_kind,
            )
        is_fr = "Appelle" in emerg_step
        if in_before:
            reply_text = (
                f"Ce que tu décris peut être urgent. {emerg_step} Je mets la synthèse de côté."
                if is_fr
                else f"What you're describing could be urgent. {emerg_step} I'm setting the pre-visit brief aside."
            )
        else:
            reply_text = (
                f"Ce que tu décris peut être urgent. {emerg_step}"
                if is_fr
                else f"What you're describing could be urgent. {emerg_step}"
            )
        session["messages"].append({
            "id": str(uuid.uuid4())[:8],
            "role": "assistant",
            "text": reply_text,
            "model": "rule-b4",
            "saved_ids": [],
            "updated_ids": [],
            "skipped_count": 0,
            "escalation_ids": [esc_item["id"]],
            "created_at": _now_iso(),
        })
        session["llm_history"].append({"role": "user", "content": message})
        session["llm_history"].append({"role": "assistant", "content": reply_text})
        trace_entry = {
            "id": str(uuid.uuid4())[:8],
            "session_id": session["id"],
            "session_date": session["date_label"],
            "input_preview": message[:120],
            "model": "rule-b4",
            "injected_memory_ids": [],
            "tool_calls": [{
                "step": 1,
                "name": "escalate_to_doctor",
                "input": {"urgency": "emergency_now", "recommended_next_step": emerg_step},
                "output": {
                    "status": "urgent_exit" if in_before else "emergency_escalated",
                    "before_state": before.get("state"),
                },
            }],
            "latency_ms": 1,
            "input_tokens": 0,
            "output_tokens": 0,
            "created_at": _now_iso(),
        }
        state["traces"].insert(0, trace_entry)
        state["traces"] = state["traces"][:30]
        state["totals"]["turns"] += 1
        before["draft_text"] = ""
        before["last_error"] = None
        save_state(state)
        return {"trace": trace_entry, "state": state}

    # IMPORTANT: Only pass THIS session's messages — cross-session recall comes strictly from curated Memory!
    working_input: list[dict[str, Any]] = _history_to_interaction_steps(session["llm_history"][-16:])
    working_input.append({"type": "user_input", "content": [{"type": "text", "text": message}]})

    due_before = due_commitments(state)
    surfaced_commitment_id = due_before[0]["id"] if due_before else None
    system_prompt, injected_memory_ids = _build_system_prompt(state, session, increment_commitments=False)

    started = time.perf_counter()
    tool_calls_trace: list[dict[str, Any]] = []
    saved_ids: list[str] = []
    updated_ids: list[str] = []
    skipped_items: list[dict[str, Any]] = []
    escalation_ids: list[str] = []
    recorded_episode = False
    total_in = 0
    total_out = 0
    final_text_parts: list[str] = []

    max_steps = 6
    try:
        client = _get_client()
        for step in range(max_steps):
            interaction = client.interactions.create(
                model=model_id,
                store=False,
                system_instruction=system_prompt,
                tools=CHAT_TOOLS,
                generation_config={"thinking_level": "low"},
                input=working_input,
            )
            step_in, step_out = _extract_usage(interaction)
            total_in += step_in
            total_out += step_out

            steps = list(getattr(interaction, "steps", None) or [])
            _append_model_steps(working_input, steps)

            function_calls = _extract_function_calls(interaction)
            step_text = _extract_text(interaction)

            if not function_calls:
                if step_text:
                    final_text_parts.append(step_text)
                break

            for fc in function_calls:
                fc_args = dict(getattr(fc, "arguments", None) or {})
                fc_id = getattr(fc, "id", "") or f"call_{step}_{fc.name}"
                result_payload, meta = _execute_tool(fc.name, fc_args, state, session)
                tool_calls_trace.append({
                    "step": step + 1,
                    "name": fc.name,
                    "input": fc_args,
                    "output": result_payload,
                })
                if meta["kind"] == "saved":
                    saved_ids.append(meta["item"]["id"])
                elif meta["kind"] == "updated":
                    updated_ids.append(meta["item"]["id"])
                elif meta["kind"] == "skipped":
                    skipped_items.append(meta["item"])
                elif meta["kind"] == "escalation":
                    escalation_ids.append(meta["item"]["id"])
                elif meta["kind"] == "episode":
                    recorded_episode = True

                working_input.append({
                    "type": "function_result",
                    "name": fc.name,
                    "call_id": fc_id,
                    "result": [{"type": "text", "text": json.dumps(result_payload)}],
                })

            # Refresh system prompt so updated slots / next_question apply on the very next step
            system_prompt, _ = _build_system_prompt(state, session, increment_commitments=False)
    except Exception as exc:
        # Rule B12: preserve Camille's unsent text & drop unacknowledged duplicate user message
        if session["messages"] and session["messages"][-1]["role"] == "user":
            session["messages"].pop()
        before["draft_text"] = message
        before["last_error"] = str(exc)
        save_state(state)
        raise

    # Only increment overdue commitment surfaced_count after a successful response
    if surfaced_commitment_id:
        for c in state.get("commitments", []):
            if c.get("id") == surfaced_commitment_id and c.get("status") == "scheduled":
                c["surfaced_count"] = c.get("surfaced_count", 0) + 1
                break

    latency_ms = int((time.perf_counter() - started) * 1000)
    reply_text = "\n\n".join(t.strip() for t in final_text_parts if t.strip()).strip()
    reply_text = _guard_no_read_claim(reply_text, state)

    # Advance TELL -> CLARIFY once a complaint or slot is described in Before mode
    if before.get("phase") == "before" and before.get("state") == "TELL":
        if recorded_episode or _next_unfilled_slot(state) is not None:
            transition_before_state(state, "CLARIFY")

    before["draft_text"] = ""
    before["last_error"] = None

    session["messages"].append({
        "id": str(uuid.uuid4())[:8],
        "role": "assistant",
        "text": reply_text,
        "model": model_id,
        "saved_ids": saved_ids,
        "updated_ids": updated_ids,
        "skipped_count": len(skipped_items),
        "escalation_ids": escalation_ids,
        "created_at": _now_iso(),
    })

    session["llm_history"].append({"role": "user", "content": message})
    session["llm_history"].append({"role": "assistant", "content": reply_text or "(memory updated)"})

    trace_entry = {
        "id": str(uuid.uuid4())[:8],
        "session_id": session["id"],
        "session_date": session["date_label"],
        "input_preview": message[:120],
        "model": model_id,
        "injected_memory_ids": injected_memory_ids,
        "tool_calls": tool_calls_trace,
        "latency_ms": latency_ms,
        "input_tokens": total_in,
        "output_tokens": total_out,
        "created_at": _now_iso(),
    }
    state["traces"].insert(0, trace_entry)
    state["traces"] = state["traces"][:30]
    state["totals"]["turns"] += 1
    state["totals"]["input_tokens"] += total_in
    state["totals"]["output_tokens"] += total_out

    save_state(state)
    return {
        "trace": trace_entry,
        "state": state,
    }


def summarize_doctor_visit(
    transcript: str,
    appointment_date: str,
    doctor_name: str = "",
    specialty: str = "",
    model: str = DEFAULT_MODEL,
    followup_points: list[str] | None = None,
    uncovered_points: list[str] | None = None,
) -> dict[str, Any]:
    """
    Processes a recorded doctor–patient conversation:
    - Generates a grounded structured visit summary
    - Saves conversation + summary to the chronological medical history timeline on appointment_date
    - Syncs durable clinical updates to Memory Vault (and skips small talk via skip_memory)
    - Drops a clean Visit Summary Card into the active session so the user can ask follow-ups
    """
    model_id = _resolve_model(model)
    state = load_state()
    session = _get_active_session(state)
    client = _get_client()

    lang = normalize_lang(state.get("lang"))
    is_fr = lang == "fr"
    clean_date = appointment_date.strip() or datetime.now().strftime("%Y-%m-%d")
    date_display = _format_date_display(clean_date, lang=lang)
    clean_doctor = doctor_name.strip() or ("Médecin" if is_fr else "Doctor")
    clean_specialty = specialty.strip()
    clean_followup_points = [str(p).strip() for p in (followup_points or []) if str(p).strip()]
    clean_uncovered_points = [str(p).strip() for p in (uncovered_points or []) if str(p).strip()]

    # Build system prompt combining visit rules + existing memory
    active_mems = [m for m in state["memories"] if m["status"] == "active"]
    injected_memory_ids = [m["id"] for m in active_mems]
    mem_block = (
        "\n".join(
            f"- {m['id']} [{m['category']} | {m['salience']}] (noted {m['noted_date']}): {m['fact']}"
            for m in active_mems
        )
        if active_mems
        else "(No prior memories saved yet.)"
    )
    visit_lang_block = (
        "## Response Language\nWrite `title`, `summary`, `key_findings`, `plan_and_medications`, `follow_ups`, any new memories, and your confirmation note in warm, natural French (use friendly 'tu' tone)."
        if is_fr
        else "## Response Language\nWrite `title`, `summary`, `key_findings`, `plan_and_medications`, `follow_ups`, any new memories, and your confirmation note in clear English."
    )
    system_prompt = (
        VISIT_SYSTEM_PROMPT.strip()
        + f"\n\n{visit_lang_block}"
        + f"\n\n## Appointment Context\nDate: {date_display} ({clean_date})\n"
        + f"Clinician: {clean_doctor}"
        + (f" ({clean_specialty})" if clean_specialty else "")
        + f"\n\n## Active Longitudinal Memory\n{mem_block}"
    )

    visit_tools = [
        RECORD_VISIT_TOOL,
        *[
            t
            for t in TOOLS
            if t["name"]
            in (
                "save_memory",
                "update_or_resolve_memory",
                "skip_memory",
                # The visit is where the questions Mo could not answer get answered.
                # Without this the doctor fills a slot and the table never hears,
                # so Mo re-asks next session what the doctor settled last week.
                "record_episode_slots",
                "propose_clinical_fact",
                "record_commitment",
            )
        ],
    ]

    user_prompt = (
        f"Here is the live transcript from my appointment on {date_display} with {clean_doctor}"
        + (f" ({clean_specialty})" if clean_specialty else "")
        + ":\n\n"
        + transcript.strip()
    )
    working_input: list[dict[str, Any]] = [
        {"type": "user_input", "content": [{"type": "text", "text": user_prompt}]}
    ]

    started = time.perf_counter()
    tool_calls_trace: list[dict[str, Any]] = []
    saved_ids: list[str] = []
    saved_memory_items: list[dict[str, Any]] = []
    updated_ids: list[str] = []
    skipped_items: list[dict[str, Any]] = []
    created_pending_items: list[dict[str, Any]] = []
    created_commitments: list[dict[str, Any]] = []
    recorded_summary: dict[str, Any] | None = None
    total_in = 0
    total_out = 0
    final_text_parts: list[str] = []

    # Tag any memories saved during this visit with the appointment date
    visit_session_proxy = {**session, "date_label": date_display}

    for step in range(6):
        interaction = client.interactions.create(
            model=model_id,
            store=False,
            system_instruction=system_prompt,
            tools=visit_tools,
            generation_config={"thinking_level": "low"},
            input=working_input,
        )
        step_in, step_out = _extract_usage(interaction)
        total_in += step_in
        total_out += step_out

        steps = list(getattr(interaction, "steps", None) or [])
        _append_model_steps(working_input, steps)

        function_calls = _extract_function_calls(interaction)
        step_text = _extract_text(interaction)

        if not function_calls:
            if step_text:
                final_text_parts.append(step_text)
            break

        for fc in function_calls:
            fc_args = dict(getattr(fc, "arguments", None) or {})
            fc_id = getattr(fc, "id", "") or f"call_{step}_{fc.name}"
            if fc.name == "record_visit_summary":
                recorded_summary = fc_args
                result_payload = {"status": "visit_summary_captured"}
            else:
                result_payload, meta = _execute_tool(fc.name, fc_args, state, visit_session_proxy)
                if meta["kind"] == "saved":
                    saved_ids.append(meta["item"]["id"])
                    saved_memory_items.append(meta["item"])
                elif meta["kind"] == "updated":
                    updated_ids.append(meta["item"]["id"])
                elif meta["kind"] == "skipped":
                    skipped_items.append(meta["item"])
                elif meta["kind"] == "pending_fact":
                    created_pending_items.append(meta["item"])
                elif meta["kind"] == "commitment":
                    created_commitments.append(meta["item"])

            tool_calls_trace.append({
                "step": step + 1,
                "name": fc.name,
                "input": fc_args,
                "output": result_payload,
            })
            working_input.append({
                "type": "function_result",
                "name": fc.name,
                "call_id": fc_id,
                "result": [{"type": "text", "text": json.dumps(result_payload)}],
            })

    latency_ms = int((time.perf_counter() - started) * 1000)
    reply_text = "\n\n".join(t.strip() for t in final_text_parts if t.strip()).strip()

    # If the model answered in prose without calling record_visit_summary, ask once more with tool_choice="any".
    if recorded_summary is None:
        try:
            retry_input = working_input + [{
                "type": "user_input",
                "content": [{
                    "type": "text",
                    "text": (
                        "You have not recorded the visit yet. Call record_visit_summary now, "
                        "grounded strictly in the transcript above. Do not reply in prose."
                    ),
                }],
            }]
            retry = client.interactions.create(
                model=model_id,
                store=False,
                system_instruction=system_prompt,
                tools=[RECORD_VISIT_TOOL],
                generation_config={"thinking_level": "low", "tool_choice": "any"},
                input=retry_input,
            )
            r_in, r_out = _extract_usage(retry)
            total_in += r_in
            total_out += r_out
            for fc in _extract_function_calls(retry):
                if fc.name == "record_visit_summary":
                    fc_args = dict(getattr(fc, "arguments", None) or {})
                    recorded_summary = fc_args
                    tool_calls_trace.append({"name": fc.name, "input": fc_args, "retry": True})
                    break
        except Exception:
            # The fallback below still produces a usable record.
            pass

    # Fallback summary if the model replied in prose without calling record_visit_summary
    if recorded_summary is None:
        recorded_summary = {
            "title": f"Visit with {clean_doctor}",
            "summary": reply_text or "Doctor visit recorded and saved to your medical timeline.",
            "key_findings": [],
            "plan_and_medications": [],
            "follow_ups": [],
        }

    visit_id = f"visit_{state['next_visit_num']}"
    state["next_visit_num"] += 1

    # Rule A10 provenance tagging: link all artifacts created during THIS visit to visit_id
    for m in saved_memory_items:
        m["visit_id"] = visit_id
    for p in created_pending_items:
        p["visit_id"] = visit_id
    for c in created_commitments:
        c["visit_id"] = visit_id

    # Always save a durable visit memory (summary + full transcript) into the user's longitudinal memory
    visit_mem_id = f"mem_{state['next_memory_num']}"
    state["next_memory_num"] += 1
    mem_ts = _now_iso()
    visit_memory = {
        "id": visit_mem_id,
        "fact": f"{recorded_summary['title']} ({clean_doctor}) — {recorded_summary['summary']}",
        "category": "doctor_visit",
        "salience": "high",
        "is_temporary": False,
        "status": "active",
        "noted_date": date_display,
        "source_session": session["id"],
        "visit_id": visit_id,
        "doctor_name": clean_doctor,
        "specialty": clean_specialty,
        "visit_title": recorded_summary["title"],
        "visit_summary": recorded_summary["summary"],
        "key_findings": recorded_summary.get("key_findings", []),
        "plan_and_medications": recorded_summary.get("plan_and_medications", []),
        "follow_ups": recorded_summary.get("follow_ups", []),
        "transcript": transcript.strip(),
        "created_at": mem_ts,
        "last_updated_at": mem_ts,
        "history": [],
    }
    state["memories"].insert(0, visit_memory)
    saved_ids.append(visit_mem_id)

    visit_record = {
        "id": visit_id,
        "memory_id": visit_mem_id,
        "appointment_date": clean_date,
        "date_display": date_display,
        "doctor_name": clean_doctor,
        "specialty": clean_specialty,
        "title": recorded_summary["title"],
        "summary": recorded_summary["summary"],
        "key_findings": recorded_summary.get("key_findings", []),
        "plan_and_medications": recorded_summary.get("plan_and_medications", []),
        "follow_ups": recorded_summary.get("follow_ups", []),
        "followup_points": clean_followup_points,
        "uncovered_points": clean_uncovered_points,
        "transcript": transcript.strip(),
        "saved_memory_ids": saved_ids,
        "updated_memory_ids": updated_ids,
        "skipped_count": len(skipped_items),
        "session_id": session["id"],
        "created_at": mem_ts,
    }

    # --- Post-visit rules. Nothing below consults the model. ---
    # Scope pending confirmations and unsourced_quantities strictly to items created in THIS visit
    visit_record["pending_confirmation_ids"] = [p["id"] for p in created_pending_items]

    # Any dose in the summary must have been proposed. A number with no
    # provenance is not evidence, so flag it rather than let it stand.
    summary_blob = " ".join(
        [visit_record["summary"], *visit_record["key_findings"], *visit_record["plan_and_medications"]]
    )
    proposed_blob = " ".join(p["proposed_text"] for p in created_pending_items)
    visit_record["unsourced_quantities"] = [
        q for q in re.findall(r"\b\d+(?:[.,]\d+)?\s?(?:mg|ml|g|µg|mcg|UI|IU)\b", summary_blob, re.I)
        if q.lower() not in proposed_blob.lower()
    ]

    scheduled = schedule_commitments(state, clean_date)
    visit_record["scheduled_commitment_ids"] = (
        [c["id"] for c in created_commitments]
        if created_commitments
        else [c["id"] for c in scheduled if c.get("visit_id") == visit_id]
    )
    episode_labels = {
        e["label"] for e in state.get("episodes", [])
        if any(s.get("session_date") == date_display for s in (e.get("slots") or {}).values())
    }
    visit_record["episodes_under_care"] = reconcile_episodes(state, clean_date, episode_labels)

    # Mark any active Guided During visit as handed off so reopening During won't treat it as in progress
    if isinstance(state.get("during"), dict):
        state["during"]["state"] = "HANDOFF_AFTER"

    state["visits"].append(visit_record)
    # Keep medical history timeline ordered chronologically (newest first or sortable on client)
    state["visits"].sort(key=lambda v: (v.get("appointment_date", ""), v.get("created_at", "")), reverse=True)

    # Drop the visit summary card directly into the active session timeline
    session["messages"].append({
        "id": str(uuid.uuid4())[:8],
        "role": "visit",
        "visit_id": visit_id,
        "text": reply_text or f"Saved your {date_display} appointment with {clean_doctor} to your medical timeline.",
        "model": model_id,
        "saved_ids": saved_ids,
        "updated_ids": updated_ids,
        "skipped_count": len(skipped_items),
        "created_at": _now_iso(),
    })

    # Seed session LLM history so the member can immediately ask follow-up questions about what the doctor said
    session["llm_history"].append({
        "role": "user",
        "content": f"[RECORDED DOCTOR VISIT — {date_display} with {clean_doctor}]\nSummary: {visit_record['summary']}\nPlan: {'; '.join(visit_record['plan_and_medications'])}\nTranscript:\n{transcript.strip()[:2500]}",
    })
    session["llm_history"].append({
        "role": "assistant",
        "content": reply_text or f"I've saved your {date_display} visit with {clean_doctor} to your medical history timeline.",
    })

    trace_entry = {
        "id": str(uuid.uuid4())[:8],
        "session_id": session["id"],
        "session_date": f"Visit · {date_display}",
        "input_preview": f"[Doctor Visit · {clean_doctor}] {transcript.strip()[:90]}",
        "model": model_id,
        "injected_memory_ids": injected_memory_ids,
        "tool_calls": tool_calls_trace,
        "latency_ms": latency_ms,
        "input_tokens": total_in,
        "output_tokens": total_out,
        "created_at": _now_iso(),
    }
    state["traces"].insert(0, trace_entry)
    state["traces"] = state["traces"][:30]
    state["totals"]["turns"] += 1
    state["totals"]["input_tokens"] += total_in
    state["totals"]["output_tokens"] += total_out

    save_state(state)
    return {
        "visit": visit_record,
        "trace": trace_entry,
        "state": state,
    }


def generate_mo_visit_share(
    transcript: str = "",
    prompt_text: str = "",
    lang: str = "en-US",
    model: str = DEFAULT_MODEL,
) -> dict[str, Any]:
    """Generate a concise text-only recall when the member explicitly invites Mo to chime in during a visit."""
    model_id = _resolve_model(model)
    state = load_state()
    session = _get_active_session(state)
    client = _get_client()

    is_fr = (lang or "").lower().startswith("fr")
    target_lang = "French" if is_fr else "English"

    active_mems = [m for m in state.get("memories", []) if m.get("status") == "active"]
    resolved_mems = [m for m in state.get("memories", []) if m.get("status") != "active"]
    injected_memory_ids = [m["id"] for m in active_mems]
    mem_block = (
        "\n".join(
            f"- {m['id']} [{m['category']} | {m['salience']}] (noted {m['noted_date']}): {m['fact']}"
            for m in active_mems
        )
        if active_mems
        else "(No active memories saved.)"
    )
    resolved_block = (
        "\n".join(
            f"- {m['id']} [{m['status']} | {m['category']}] ({m['noted_date']}): {m['fact']}"
            for m in resolved_mems[-10:]
        )
        if resolved_mems
        else "(None.)"
    )

    visits = state.get("visits", [])
    if visits:
        v_lines = []
        for v in sorted(visits, key=lambda x: x.get("appointment_date", ""))[-6:]:
            plan_txt = "; ".join(v.get("plan_and_medications", [])[:3])
            v_lines.append(
                f"- {v['date_display']} ({v.get('doctor_name') or 'Doctor'}"
                f"{' · ' + v['specialty'] if v.get('specialty') else ''}): "
                f"{v['title']} — {v['summary']}"
                + (f" Plan: {plan_txt}" if plan_txt else "")
            )
        visits_block = "\n".join(v_lines)
    else:
        visits_block = "(No past recorded visits.)"

    open_episodes = [e for e in state.get("episodes", []) if e.get("status") == "open"]
    if open_episodes:
        ep_lines = []
        for e in open_episodes[:4]:
            filled = ", ".join(f"{k}: {v['member_said']}" for k, v in (e.get("slots") or {}).items()) or "none"
            ep_lines.append(f"- {e['label']} (opened {e['opened_session']}): {filled}")
        episodes_block = "\n".join(ep_lines)
    else:
        episodes_block = "(No open complaints recorded.)"

    system_prompt = (
        f"{MO_VISIT_SHARE_PROMPT.strip()}\n\n"
        f"## Requested Language\n{target_lang}\n\n"
        f"## Active Longitudinal Memory\n{mem_block}\n\n"
        f"## Resolved Past History\n{resolved_block}\n\n"
        f"## Open Complaints & History Slots\n{episodes_block}\n\n"
        f"## Recorded Doctor Visits\n{visits_block}"
    )

    user_parts = []
    if transcript.strip():
        user_parts.append(f"Recent visit transcript:\n{transcript.strip()[-3500:]}")
    if prompt_text.strip():
        user_parts.append(f"Camille just prompted you: \"{prompt_text.strip()}\"")
    else:
        user_parts.append("Camille just invited you to chime in with what is relevant from her saved memory.")
    user_parts.append(
        f"Reply in {target_lang}, grounded strictly in her saved memory and past visits "
        "(2-3 short sentences for specific questions, or crisp scannable bullets if she asked for a medical history summary)."
    )
    user_content = "\n\n".join(user_parts)

    started = time.perf_counter()
    interaction = client.interactions.create(
        model=model_id,
        store=False,
        system_instruction=system_prompt,
        generation_config={"thinking_level": "low"},
        input=user_content,
    )
    latency_ms = int((time.perf_counter() - started) * 1000)
    total_in, total_out = _extract_usage(interaction)

    reply_text = _extract_text(interaction)
    if not reply_text:
        reply_text = (
            "Je n'ai rien d'enregistré dans votre mémoire à ce sujet."
            if is_fr
            else "I don't have anything saved in your memory about that."
        )

    trace_entry = {
        "id": str(uuid.uuid4())[:8],
        "session_id": session["id"],
        "session_date": "During · Mo chime-in",
        "input_preview": (prompt_text.strip() or transcript.strip() or "Mo chime-in")[:120],
        "model": model_id,
        "injected_memory_ids": injected_memory_ids,
        "tool_calls": [
            {
                "step": 1,
                "name": "mo_visit_share",
                "input": {"lang": lang, "prompt_text": prompt_text.strip()[:200]},
                "output": {"text": reply_text[:300]},
            }
        ],
        "latency_ms": latency_ms,
        "input_tokens": total_in,
        "output_tokens": total_out,
        "created_at": _now_iso(),
    }
    state["traces"].insert(0, trace_entry)
    state["traces"] = state["traces"][:30]
    state["totals"]["input_tokens"] += total_in
    state["totals"]["output_tokens"] += total_out
    save_state(state)

    return {
        "text": reply_text,
        "referenced_memory_ids": injected_memory_ids,
        "trace": trace_entry,
        "state": state,
    }


_AUDIO_MIME_ALIASES = {
    "audio/mp4": "audio/m4a",
    "audio/x-m4a": "audio/m4a",
    "audio/x-wav": "audio/wav",
    "audio/wave": "audio/wav",
    "video/webm": "audio/webm",
}
_LANG_SHORT_TO_BCP47 = {
    "en": "en-US",
    "fr": "fr-FR",
}


def _normalize_audio_mime(mime_type: str | None) -> str:
    base = (mime_type or "audio/webm").split(";", 1)[0].strip().lower()
    if not base:
        return "audio/webm"
    return _AUDIO_MIME_ALIASES.get(base, base)


def _normalize_language_codes(lang: str | None) -> list[str]:
    clean = (lang or "").strip()
    if not clean:
        return []
    mapped = _LANG_SHORT_TO_BCP47.get(clean.lower())
    if mapped:
        return [mapped]
    return [clean]


def transcribe_audio(
    audio_base64: str,
    mime_type: str = "audio/webm",
    lang: str = "en-US",
) -> dict[str, Any]:
    """Transcribe an inline base64 audio clip using Gemini 3.5 Transcribe (`v1beta`)."""
    raw = (audio_base64 or "").strip()
    if "," in raw[:80] and raw.lower().startswith("data:"):
        raw = raw.split(",", 1)[1].strip()
    if not raw:
        return {"text": "", "model": TRANSCRIBE_MODEL, "latency_ms": 0}

    clean_mime = _normalize_audio_mime(mime_type)
    language_codes = _normalize_language_codes(lang)

    client = _get_client()
    started = time.perf_counter()
    interaction = client.interactions.create(
        model=TRANSCRIBE_MODEL,
        api_version="v1beta",
        store=False,
        input=[{
            "type": "audio",
            "data": raw,
            "mime_type": clean_mime,
        }],
        generation_config={
            "transcription_config": {
                "language_codes": language_codes,
            }
        },
    )
    latency_ms = int((time.perf_counter() - started) * 1000)
    text = _extract_text(interaction)
    total_in, total_out = _extract_usage(interaction)

    if total_in or total_out:
        try:
            state = load_state()
            state.setdefault("totals", {"turns": 0, "input_tokens": 0, "output_tokens": 0})
            state["totals"]["input_tokens"] = state["totals"].get("input_tokens", 0) + total_in
            state["totals"]["output_tokens"] = state["totals"].get("output_tokens", 0) + total_out
            save_state(state)
        except Exception:
            pass

    return {
        "text": text,
        "model": TRANSCRIBE_MODEL,
        "latency_ms": latency_ms,
    }


def get_live_client() -> genai.Client:
    """Return a Google GenAI client configured for v1beta Live API streaming."""
    api_key = os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
    if not api_key:
        raise RuntimeError("Missing GEMINI_API_KEY in environment.")
    return genai.Client(api_key=api_key, http_options={"api_version": "v1beta"})


def build_live_transcribe_config(lang: str = "en-US") -> genai_types.LiveConnectConfig:
    """Build LiveConnectConfig for real-time verbatim transcription with interim + final events."""
    language_codes = _normalize_language_codes(lang)
    return genai_types.LiveConnectConfig(
        response_modalities=["TEXT"],
        input_audio_transcription=genai_types.AudioTranscriptionConfig(
            language_codes=language_codes,
            mode="VERBATIM",
        ),
    )
