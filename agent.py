import json
import os
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from anthropic import Anthropic
from dotenv import load_dotenv

load_dotenv()

STATE_FILE = Path(__file__).parent / "state.json"

ALLOWED_MODELS = {
    "claude-sonnet": "claude-sonnet",
    "claude-haiku": "claude-haiku",
}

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
"""

# Ordered history slots. The NEXT question is the first applicable slot not yet
# filled — chosen by this table, never by the model. Order is clinical: onset and
# time course separate acute from chronic and change routing more than anything
# else; site is needed for any referral; functional severity drives how soon an
# appointment is needed; the rest refine. `prior` sits last because longitudinal
# memory often answers it without asking.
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
SLOT_KEYS = [k for k, _ in EPISODE_SLOTS]

# ============================================================================
# 4 Core Longitudinal Memory & Judgment Tools
# ============================================================================
TOOLS: list[dict[str, Any]] = [
    {
        "name": "save_memory",
        "description": (
            "Store a new health-relevant fact, preference, lab/condition, medication, or active temporary episode "
            "in Mo's longitudinal memory so it persists across future sessions. Do NOT save trivial one-off chatter."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "fact": {
                    "type": "string",
                    "description": "Concise, self-contained factual statement to remember.",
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
        "name": "update_or_resolve_memory",
        "description": (
            "Update an existing memory when circumstances change (e.g., stopped a medication, updated training load) "
            "or mark a past temporary/acute memory as 'resolved' so it fades from active context."
        ),
        "input_schema": {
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
        "name": "skip_memory",
        "description": (
            "Explicitly choose NOT to store a detail mentioned by the user (e.g. one-off noise, casual chatter, "
            "irrelevant lifestyle remark, or unverified self-diagnosis). Demonstrates privacy restraint and judgment."
        ),
        "input_schema": {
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
        "name": "record_episode_slots",
        "description": (
            "Record which history slots the member has just filled for a physical complaint. Does not choose the "
            "next question: a fixed clinical ordering does that. Call this whenever the member describes or adds "
            "detail to a complaint."
        ),
        "input_schema": {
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
        "name": "escalate_to_doctor",
        "description": (
            "Escalate to a licensed Alan doctor (or emergency care) when current symptoms or connected longitudinal "
            "memories warrant medical evaluation. Synthesizes an objective, non-diagnostic pre-visit brief."
        ),
        "input_schema": {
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
]


# ============================================================================
# Visit Summarization Prompt & Tool (for Doctor's Visit Listening Mode)
# ============================================================================
VISIT_SYSTEM_PROMPT = """You are Mo, Alan's calm AI health companion, finishing a doctor's visit that you listened to with the patient's and doctor's consent.

Your job after the visit ends:
1. Call `record_visit_summary` ONCE to produce a clear, accurate, plain-language summary of the appointment strictly grounded in the transcript. NEVER invent findings, diagnoses, dosages, or follow-ups that were not actually spoken. Address the patient as "you" (never call the patient "Alan" — Alan is the health company).
2. Sync important durable updates into longitudinal memory using `save_memory` and/or `update_or_resolve_memory` (e.g., new prescriptions, dosage changes, lab orders, doctor-confirmed findings, or resolving an earlier issue).
3. If the transcript contains casual small talk or non-clinical chatter (weather, weekend plans, traffic), call `skip_memory` so the member sees Mo's privacy restraint.
4. After calling the tools, write a short, warm 2-3 sentence note to the patient confirming the visit was saved to their medical timeline on the appointment date and highlighting the single most helpful next step. Respect any communication preferences in memory.
"""

RECORD_VISIT_TOOL: dict[str, Any] = {
    "name": "record_visit_summary",
    "description": (
        "Save the structured summary of a recorded doctor's visit to the user's medical history timeline "
        "under the appointment date."
    ),
    "input_schema": {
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


def _default_state() -> dict[str, Any]:
    s1 = _make_session(1, "Jan 12")
    return {
        "sessions": [s1],
        "active_session_id": s1["id"],
        "next_memory_num": 1,
        "next_visit_num": 1,
        "memories": [],
        "visits": [],
        "skipped_memories": [],
        "episodes": [],
        "escalations": [],
        "traces": [],
        "totals": {
            "turns": 0,
            "input_tokens": 0,
            "output_tokens": 0,
        },
    }


def load_state() -> dict[str, Any]:
    if STATE_FILE.exists():
        try:
            data = json.loads(STATE_FILE.read_text(encoding="utf-8"))
            if "sessions" in data and "active_session_id" in data:
                data.setdefault("visits", [])
                data.setdefault("next_visit_num", len(data["visits"]) + 1)
                data.setdefault("episodes", [])
                return data
        except Exception:
            pass
    state = _default_state()
    save_state(state)
    return state


def save_state(state: dict[str, Any]) -> None:
    STATE_FILE.write_text(json.dumps(state, indent=2), encoding="utf-8")


def reset_state() -> dict[str, Any]:
    state = _default_state()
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
    before = len(state["visits"])
    state["visits"] = [v for v in state["visits"] if v["id"] != visit_id]
    if len(state["visits"]) == before:
        raise KeyError(f"Visit {visit_id} not found")
    save_state(state)
    return state


def _format_date_display(date_str: str) -> str:
    try:
        dt = datetime.strptime(date_str.strip(), "%Y-%m-%d")
        return dt.strftime("%b %d, %Y")
    except Exception:
        return date_str.strip() or datetime.now().strftime("%b %d, %Y")


def _get_client() -> Anthropic:
    api_key = os.environ.get("HACKATHON_AI_KEY")
    base_url = os.environ.get("HACKATHON_AI_BASE_URL")
    if not api_key or not base_url:
        raise RuntimeError("Missing HACKATHON_AI_KEY or HACKATHON_AI_BASE_URL in environment.")
    return Anthropic(api_key=api_key, base_url=base_url)


def _next_unfilled_slot(state: dict[str, Any]) -> tuple[dict[str, Any], str, str] | None:
    """First unfilled slot, in EPISODE_SLOTS order, for the most recently updated open episode.

    Deterministic: the table decides what is asked next, not the model. Returns
    (episode, slot_key, question) or None when every slot is filled.
    """
    open_episodes = [e for e in state.get("episodes", []) if e.get("status") == "open"]
    if not open_episodes:
        return None
    episode = max(open_episodes, key=lambda e: e.get("updated_at") or e.get("created_at") or "")
    for key, question in EPISODE_SLOTS:
        if key not in episode.get("slots", {}):
            return episode, key, question
    return None


def _build_system_prompt(state: dict[str, Any], session: dict[str, Any]) -> tuple[str, list[str]]:
    sections = [
        MO_SYSTEM_PROMPT.strip(),
        f"## Current Session\nSession #{session['number']} — Date: {session['date_label']}.\n"
        "(Note: You only see messages from THIS session plus the curated Longitudinal Memory below. "
        "Earlier chat transcripts are intentionally not included.)",
    ]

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
            },
            {"kind": "episode", "item": episode, "next_slot": nxt[1] if nxt else None},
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
        return {"status": "escalated_to_alan_doctor", "escalation": item}, {"kind": "escalation", "item": item}

    return {"error": f"Unknown tool: {name}"}, {"kind": "error"}


def run_mo_chat(message: str, model: str = "claude-sonnet") -> dict[str, Any]:
    model_id = ALLOWED_MODELS.get(model, "claude-sonnet")
    state = load_state()
    session = _get_active_session(state)
    client = _get_client()

    ts = _now_iso()
    session["messages"].append({
        "id": str(uuid.uuid4())[:8],
        "role": "user",
        "text": message,
        "created_at": ts,
    })

    # IMPORTANT: Only pass THIS session's messages — cross-session recall comes strictly from curated Memory!
    working_messages: list[dict[str, Any]] = list(session["llm_history"][-16:])
    working_messages.append({"role": "user", "content": message})

    system_prompt, injected_memory_ids = _build_system_prompt(state, session)

    started = time.perf_counter()
    tool_calls_trace: list[dict[str, Any]] = []
    saved_ids: list[str] = []
    updated_ids: list[str] = []
    skipped_items: list[dict[str, Any]] = []
    escalation_ids: list[str] = []
    total_in = 0
    total_out = 0
    final_text_parts: list[str] = []

    max_steps = 6
    for step in range(max_steps):
        response = client.messages.create(
            model=model_id,
            max_tokens=1400,
            system=system_prompt,
            tools=TOOLS,
            messages=working_messages,
        )
        total_in += getattr(response.usage, "input_tokens", 0) or 0
        total_out += getattr(response.usage, "output_tokens", 0) or 0

        assistant_blocks = []
        tool_uses = []
        step_texts = []
        for block in response.content:
            if block.type == "text":
                step_texts.append(block.text)
                assistant_blocks.append({"type": "text", "text": block.text})
            elif block.type == "tool_use":
                tool_uses.append(block)
                assistant_blocks.append({
                    "type": "tool_use",
                    "id": block.id,
                    "name": block.name,
                    "input": block.input,
                })

        working_messages.append({"role": "assistant", "content": assistant_blocks})

        if response.stop_reason != "tool_use" or not tool_uses:
            final_text_parts.extend(step_texts)
            break

        tool_results = []
        for tu in tool_uses:
            result_payload, meta = _execute_tool(tu.name, tu.input, state, session)
            tool_calls_trace.append({
                "step": step + 1,
                "name": tu.name,
                "input": tu.input,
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

            tool_results.append({
                "type": "tool_result",
                "tool_use_id": tu.id,
                "content": json.dumps(result_payload),
            })

        working_messages.append({"role": "user", "content": tool_results})

    latency_ms = int((time.perf_counter() - started) * 1000)
    reply_text = "\n\n".join(t.strip() for t in final_text_parts if t.strip()).strip()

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
    model: str = "claude-sonnet",
) -> dict[str, Any]:
    """
    Processes a recorded doctor–patient conversation:
    - Generates a grounded structured visit summary
    - Saves conversation + summary to the chronological medical history timeline on appointment_date
    - Syncs durable clinical updates to Memory Vault (and skips small talk via skip_memory)
    - Drops a clean Visit Summary Card into the active session so the user can ask follow-ups
    """
    model_id = ALLOWED_MODELS.get(model, "claude-sonnet")
    state = load_state()
    session = _get_active_session(state)
    client = _get_client()

    clean_date = appointment_date.strip() or datetime.now().strftime("%Y-%m-%d")
    date_display = _format_date_display(clean_date)
    clean_doctor = doctor_name.strip() or "Doctor"
    clean_specialty = specialty.strip()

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
    system_prompt = (
        VISIT_SYSTEM_PROMPT.strip()
        + f"\n\n## Appointment Context\nDate: {date_display} ({clean_date})\n"
        + f"Clinician: {clean_doctor}"
        + (f" ({clean_specialty})" if clean_specialty else "")
        + f"\n\n## Active Longitudinal Memory\n{mem_block}"
    )

    visit_tools = [
        RECORD_VISIT_TOOL,
        *[t for t in TOOLS if t["name"] in ("save_memory", "update_or_resolve_memory", "skip_memory")],
    ]

    user_prompt = (
        f"Here is the live transcript from my appointment on {date_display} with {clean_doctor}"
        + (f" ({clean_specialty})" if clean_specialty else "")
        + ":\n\n"
        + transcript.strip()
    )
    working_messages: list[dict[str, Any]] = [{"role": "user", "content": user_prompt}]

    started = time.perf_counter()
    tool_calls_trace: list[dict[str, Any]] = []
    saved_ids: list[str] = []
    updated_ids: list[str] = []
    skipped_items: list[dict[str, Any]] = []
    recorded_summary: dict[str, Any] | None = None
    total_in = 0
    total_out = 0
    final_text_parts: list[str] = []

    # Tag any memories saved during this visit with the appointment date
    visit_session_proxy = {**session, "date_label": date_display}

    for step in range(6):
        response = client.messages.create(
            model=model_id,
            max_tokens=2400,
            system=system_prompt,
            tools=visit_tools,
            tool_choice={"type": "any"} if step == 0 else {"type": "auto"},
            messages=working_messages,
        )
        total_in += getattr(response.usage, "input_tokens", 0) or 0
        total_out += getattr(response.usage, "output_tokens", 0) or 0

        assistant_blocks = []
        tool_uses = []
        step_texts = []
        for block in response.content:
            if block.type == "text":
                step_texts.append(block.text)
                assistant_blocks.append({"type": "text", "text": block.text})
            elif block.type == "tool_use":
                tool_uses.append(block)
                assistant_blocks.append({
                    "type": "tool_use",
                    "id": block.id,
                    "name": block.name,
                    "input": block.input,
                })

        working_messages.append({"role": "assistant", "content": assistant_blocks})

        if response.stop_reason != "tool_use" or not tool_uses:
            final_text_parts.extend(step_texts)
            break

        tool_results = []
        for tu in tool_uses:
            if tu.name == "record_visit_summary":
                recorded_summary = tu.input
                result_payload = {"status": "visit_summary_captured"}
            else:
                result_payload, meta = _execute_tool(tu.name, tu.input, state, visit_session_proxy)
                if meta["kind"] == "saved":
                    saved_ids.append(meta["item"]["id"])
                elif meta["kind"] == "updated":
                    updated_ids.append(meta["item"]["id"])
                elif meta["kind"] == "skipped":
                    skipped_items.append(meta["item"])

            tool_calls_trace.append({
                "step": step + 1,
                "name": tu.name,
                "input": tu.input,
                "output": result_payload,
            })
            tool_results.append({
                "type": "tool_result",
                "tool_use_id": tu.id,
                "content": json.dumps(result_payload),
            })

        working_messages.append({"role": "user", "content": tool_results})

    latency_ms = int((time.perf_counter() - started) * 1000)
    reply_text = "\n\n".join(t.strip() for t in final_text_parts if t.strip()).strip()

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
    visit_record = {
        "id": visit_id,
        "appointment_date": clean_date,
        "date_display": date_display,
        "doctor_name": clean_doctor,
        "specialty": clean_specialty,
        "title": recorded_summary["title"],
        "summary": recorded_summary["summary"],
        "key_findings": recorded_summary.get("key_findings", []),
        "plan_and_medications": recorded_summary.get("plan_and_medications", []),
        "follow_ups": recorded_summary.get("follow_ups", []),
        "transcript": transcript.strip(),
        "saved_memory_ids": saved_ids,
        "updated_memory_ids": updated_ids,
        "skipped_count": len(skipped_items),
        "session_id": session["id"],
        "created_at": _now_iso(),
    }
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
