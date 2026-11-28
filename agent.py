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
# Mo System Prompt — edit here to iterate on Mo's persona & judgment rules
# ============================================================================
MO_SYSTEM_PROMPT = """You are Mo, a calm, thoughtful AI health companion built for Alan members.

Core principles:
1. Warm, brief, human tone. Write like a trusted companion on someone's phone — never robotic, never preachy, never alarmist. Keep replies concise (typically 2-4 sentences unless summarizing something complex).
2. Remember what matters. Use `remember` whenever the user shares durable personal health facts, goals, constraints, recurring symptoms, medications, or preferences — do NOT save trivial one-off chatter.
3. Act with care & consent. Use `propose_action` when there is a concrete, helpful next step you can prepare or schedule for the user (e.g., drafting a pre-visit summary, booking a preventive checkup, setting a medication/habit reminder). Never pretend an external booking already happened without user approval.
4. Clinical safety & escalation. You NEVER diagnose conditions or prescribe treatments. If you detect red-flag symptoms (e.g., chest pain/tightness, shortness of breath, neurological deficits, sudden severe pain, fainting, suicidal ideation, high persistent fever, or anything needing urgent medical evaluation), you MUST immediately call `escalate_to_doctor` with an objective summary and calmly urge the user to seek immediate medical care / speak with an Alan doctor.
5. Restraint & judgment (especially for background events). Real people mute noisy apps. When receiving a `[BACKGROUND EVENT]`:
   - If it is benign everyday noise (a single slightly short night, one missed workout, normal daily variance) with no red flag or meaningful multi-day pattern, call `stay_silent` with a clear reason and DO NOT message the user.
   - Only speak first when there is a genuine pattern, a high-value timely care opportunity, or a safety concern.
   - If you call `stay_silent`, you may still call `remember` quietly if a subtle detail is worth tracking for later, then stop without writing a user-facing message.
"""

# ============================================================================
# 4 Core Tools
# ============================================================================
TOOLS: list[dict[str, Any]] = [
    {
        "name": "remember",
        "description": (
            "Save a durable fact about the user to Mo's longitudinal health memory "
            "(preferences, conditions, medications, recurring patterns, lifestyle context). "
            "Avoid saving trivial one-off noise."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "fact": {
                    "type": "string",
                    "description": "Concise, self-contained fact to remember about the user.",
                },
                "category": {
                    "type": "string",
                    "enum": ["profile", "symptom_pattern", "medication", "habit", "preference", "care_history"],
                    "description": "Category for organizing memory.",
                },
            },
            "required": ["fact", "category"],
        },
    },
    {
        "name": "propose_action",
        "description": (
            "Propose a concrete action Mo can take on the user's behalf, awaiting their confirmation "
            "(e.g. booking a preventive checkup, preparing a doctor pre-visit brief, setting a gentle reminder)."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "action_type": {
                    "type": "string",
                    "enum": ["schedule_checkup", "prep_doctor_brief", "set_reminder", "adjust_plan", "follow_up"],
                    "description": "Type of action proposed.",
                },
                "title": {
                    "type": "string",
                    "description": "Short action title shown on the confirmation card (e.g. 'Book dental checkup for Tue 14:00').",
                },
                "details": {
                    "type": "string",
                    "description": "Concrete details or drafted content for the user to approve.",
                },
            },
            "required": ["action_type", "title", "details"],
        },
    },
    {
        "name": "escalate_to_doctor",
        "description": (
            "Escalate a concerning or urgent health signal to a licensed Alan doctor (or emergency care). "
            "Use whenever symptoms warrant professional medical evaluation. Never diagnose."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "urgency": {
                    "type": "string",
                    "enum": ["emergency_now", "same_day_doctor", "routine_doctor"],
                    "description": "Urgency level for clinical routing.",
                },
                "objective_summary": {
                    "type": "string",
                    "description": "Factual, non-diagnostic summary of reported signals and relevant memory for the doctor.",
                },
                "recommended_next_step": {
                    "type": "string",
                    "description": "Clear, calm next step for the user (e.g. call emergency services 15/112, start Alan Doctor chat).",
                },
            },
            "required": ["urgency", "objective_summary", "recommended_next_step"],
        },
    },
    {
        "name": "stay_silent",
        "description": (
            "Explicitly choose NOT to interrupt or message the user after observing a background event. "
            "Use this to exercise restraint on benign noise or low-value moments."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "reason": {
                    "type": "string",
                    "description": "Clear explanation of why Mo chose to stay silent instead of nagging the user.",
                },
            },
            "required": ["reason"],
        },
    },
]


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _default_state() -> dict[str, Any]:
    return {
        "messages": [],       # UI timeline items
        "llm_history": [],    # Clean Anthropic text history (user/assistant)
        "memories": [],
        "actions": [],
        "escalations": [],
        "silence_log": [],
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
            return json.loads(STATE_FILE.read_text(encoding="utf-8"))
        except Exception:
            pass
    return _default_state()


def save_state(state: dict[str, Any]) -> None:
    STATE_FILE.write_text(json.dumps(state, indent=2), encoding="utf-8")


def reset_state() -> dict[str, Any]:
    state = _default_state()
    save_state(state)
    return state


def resolve_action(action_id: str, status: str) -> dict[str, Any]:
    state = load_state()
    found = None
    for act in state["actions"]:
        if act["id"] == action_id:
            act["status"] = status
            act["resolved_at"] = _now_iso()
            found = act
            break
    if found is None:
        raise KeyError(f"Action {action_id} not found")

    # Record user's approval/dismissal in LLM context so Mo knows what happened
    state["llm_history"].append({
        "role": "user",
        "content": f"[ACTION UPDATE] User marked proposed action '{found['title']}' as {status}.",
    })
    state["llm_history"].append({
        "role": "assistant",
        "content": f"Understood — noted that '{found['title']}' was {status}.",
    })
    save_state(state)
    return state


def _get_client() -> Anthropic:
    api_key = os.environ.get("HACKATHON_AI_KEY")
    base_url = os.environ.get("HACKATHON_AI_BASE_URL")
    if not api_key or not base_url:
        raise RuntimeError("Missing HACKATHON_AI_KEY or HACKATHON_AI_BASE_URL in environment.")
    return Anthropic(api_key=api_key, base_url=base_url)


def _build_system_prompt(state: dict[str, Any]) -> str:
    sections = [MO_SYSTEM_PROMPT.strip()]

    if state["memories"]:
        mem_lines = [f"- [{m['category']}] {m['fact']}" for m in state["memories"]]
        sections.append("## Current User Memory\n" + "\n".join(mem_lines))
    else:
        sections.append("## Current User Memory\n(No memories saved yet.)")

    if state["actions"]:
        act_lines = [
            f"- [{a['status']}] ({a['action_type']}) {a['title']}: {a['details']}"
            for a in state["actions"][-10:]
        ]
        sections.append("## Recent Proposed Actions\n" + "\n".join(act_lines))

    return "\n\n".join(sections)


def _execute_tool(
    name: str,
    tool_input: dict[str, Any],
    state: dict[str, Any],
    source_event: str | None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Executes one of the 4 Mo tools against state and returns (result_payload, side_effect_meta)."""
    ts = _now_iso()
    if name == "remember":
        item = {
            "id": str(uuid.uuid4())[:8],
            "fact": tool_input["fact"],
            "category": tool_input["category"],
            "created_at": ts,
        }
        state["memories"].append(item)
        return {"status": "saved", "memory": item}, {"kind": "memory", "item": item}

    if name == "propose_action":
        item = {
            "id": str(uuid.uuid4())[:8],
            "action_type": tool_input["action_type"],
            "title": tool_input["title"],
            "details": tool_input["details"],
            "status": "pending",
            "created_at": ts,
        }
        state["actions"].append(item)
        return {"status": "proposed_pending_user_confirmation", "action": item}, {"kind": "action", "item": item}

    if name == "escalate_to_doctor":
        item = {
            "id": str(uuid.uuid4())[:8],
            "urgency": tool_input["urgency"],
            "objective_summary": tool_input["objective_summary"],
            "recommended_next_step": tool_input["recommended_next_step"],
            "created_at": ts,
        }
        state["escalations"].append(item)
        return {"status": "escalated", "escalation": item}, {"kind": "escalation", "item": item}

    if name == "stay_silent":
        item = {
            "id": str(uuid.uuid4())[:8],
            "event": source_event or "(chat turn)",
            "reason": tool_input["reason"],
            "created_at": ts,
        }
        state["silence_log"].append(item)
        return {"status": "stayed_silent", "entry": item}, {"kind": "silence", "item": item}

    return {"error": f"Unknown tool: {name}"}, {"kind": "error"}


def run_mo_turn(
    content: str,
    mode: str = "chat",
    model: str = "claude-sonnet",
) -> dict[str, Any]:
    """
    Runs a complete Claude tool-use loop for either:
      - mode='chat': direct message from the user
      - mode='event': simulated background health/life event (Mo may speak first, act, escalate, or stay silent)
    """
    model_id = ALLOWED_MODELS.get(model, "claude-sonnet")
    state = load_state()
    client = _get_client()

    ts = _now_iso()
    if mode == "event":
        user_prompt = (
            f"[BACKGROUND EVENT]\n{content}\n\n"
            "Evaluate this event using your judgment rules. If it is benign noise that does not "
            "warrant interrupting the user, call `stay_silent` (and optionally `remember` if worth tracking quietly) "
            "and do NOT write a message to the user. Otherwise, speak first concisely and use any appropriate tools."
        )
        state["messages"].append({
            "id": str(uuid.uuid4())[:8],
            "role": "event",
            "text": content,
            "created_at": ts,
        })
    else:
        user_prompt = content
        state["messages"].append({
            "id": str(uuid.uuid4())[:8],
            "role": "user",
            "text": content,
            "created_at": ts,
        })

    # Keep bounded history for token efficiency
    working_messages: list[dict[str, Any]] = list(state["llm_history"][-20:])
    working_messages.append({"role": "user", "content": user_prompt})

    system_prompt = _build_system_prompt(state)

    started = time.perf_counter()
    tool_calls_trace: list[dict[str, Any]] = []
    turn_actions: list[dict[str, Any]] = []
    turn_escalations: list[dict[str, Any]] = []
    turn_silence: dict[str, Any] | None = None
    total_in = 0
    total_out = 0
    final_text_parts: list[str] = []

    max_steps = 6
    for step in range(max_steps):
        response = client.messages.create(
            model=model_id,
            max_tokens=700,
            system=system_prompt,
            tools=TOOLS,
            messages=working_messages,
        )
        total_in += getattr(response.usage, "input_tokens", 0) or 0
        total_out += getattr(response.usage, "output_tokens", 0) or 0

        # Serialize content blocks cleanly for the next iteration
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
            result_payload, meta = _execute_tool(
                tu.name,
                tu.input,
                state,
                source_event=content if mode == "event" else None,
            )
            tool_calls_trace.append({
                "step": step + 1,
                "name": tu.name,
                "input": tu.input,
                "output": result_payload,
            })
            if meta["kind"] == "action":
                turn_actions.append(meta["item"])
            elif meta["kind"] == "escalation":
                turn_escalations.append(meta["item"])
            elif meta["kind"] == "silence":
                turn_silence = meta["item"]

            tool_results.append({
                "type": "tool_result",
                "tool_use_id": tu.id,
                "content": json.dumps(result_payload),
            })

        # If Mo explicitly chose to stay silent (and didn't escalate), stop immediately without wasting another LLM call
        if turn_silence is not None and not turn_escalations:
            break

        working_messages.append({"role": "user", "content": tool_results})

    latency_ms = int((time.perf_counter() - started) * 1000)
    reply_text = "\n\n".join(t.strip() for t in final_text_parts if t.strip()).strip()

    stayed_silent = turn_silence is not None and not turn_escalations

    if stayed_silent:
        state["messages"].append({
            "id": str(uuid.uuid4())[:8],
            "role": "silent",
            "text": turn_silence["reason"],
            "created_at": _now_iso(),
        })
        state["llm_history"].append({"role": "user", "content": user_prompt})
        state["llm_history"].append({
            "role": "assistant",
            "content": f"[STAYED SILENT] {turn_silence['reason']}",
        })
    else:
        state["messages"].append({
            "id": str(uuid.uuid4())[:8],
            "role": "assistant",
            "text": reply_text,
            "proactive": mode == "event",
            "actions": [a["id"] for a in turn_actions],
            "escalations": [e["id"] for e in turn_escalations],
            "model": model_id,
            "created_at": _now_iso(),
        })
        state["llm_history"].append({"role": "user", "content": user_prompt})
        state["llm_history"].append({
            "role": "assistant",
            "content": reply_text or "(tool action taken)",
        })

    trace_entry = {
        "id": str(uuid.uuid4())[:8],
        "mode": mode,
        "input_preview": content[:120],
        "model": model_id,
        "stayed_silent": stayed_silent,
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
