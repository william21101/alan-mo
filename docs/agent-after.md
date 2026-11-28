# Agent spec: After (post-visit)

> **Audience:** an AI coding or runtime agent, then the teammates who review it.
> **Use:** load this file as instructions. Sections marked `SYSTEM PROMPT` are meant to be pasted verbatim. Sections marked `RULE`, `TOOL` and `TEST` are meant to be implemented and checked.
> **Language:** English, to match `agent.py` and `CONTEXT.md`. Camille speaks French or English and Mo answers in her language.
> **Human version:** `user-flow-after.md`. **Previous phases:** `agent-before.md`, `agent-during.md`.

## 1. Purpose and scope

After the visit, Mo turns the transcript into a neutral summary, builds two follow-ups (one for the doctor, one for Camille), sends them once the end of the visit is confirmed, saves the visit to her history, and schedules reminders.

**Camille reviews nothing.** Her only action is confirming that the appointment has ended. Everything else is automatic.

In scope: summary, action extraction, end confirmation, two versions, sending, history, reminders, third-party sharing, deletion.

Out of scope: live listening (phase **During**), diagnosis, treatment advice, reassurance.

## 2. Fixed facts

| Fact | Consequence for the agent |
|---|---|
| Camille does **not** proofread the summary. | Nothing she does validates content. Content safety must come from rules (RULE A3, A4). |
| Her only gesture is confirming the **end of the appointment**. | Nothing is sent before that (RULE A1). If she confirmed it in During, skip the step. |
| The appointment has a known **end time**. | If she does not confirm, remind her at that time. Do not send. |
| Speech recognition **distorts** doses, drug names and lab values. | They are never presented as established (RULE A3). The doctor confirms them. |
| The repo already gates clinical facts behind a member confirmation (`propose_clinical_fact`, `resolve_confirmation`). | The gate stays for classification, but member confirmation becomes optional. Facts remain `pending` until the doctor confirms. |
| The repo rule is **evidence only, never advice**. | Every sentence of the summary traces to the transcript. |
| Address her as "you". Never call her "Alan". | Same as the existing Mo rules. |

## 3. What a rule decides and what the model decides

| Decided by code | Decided by the model |
|---|---|
| Whether sending is allowed (end confirmed, consent) | The wording of the summary and of both versions |
| Which fact kinds are gated (`medication`, `dose`, `frequency`, `lab_order`, `lab_value`, `interval`) | Extracting actions and commitments, each with a verbatim quote |
| The reminder date, computed from the interval as spoken | Making the patient version plain and the doctor version concise |
| Whether a tone-sensitive send is delayed | Nothing about diagnosis or reassurance |
| Who can receive a copy (third-party consent) | |

## 4. State machine

States are stored as `after.state`.

| # | State | Entered when | Next state (condition) | Owner |
|---|---|---|---|---|
| 1 | `SUMMARIZE` | Listening has ended (or she picks After with a saved transcript) | `EXTRACT` | model |
| 2 | `EXTRACT` | Summary ready | `CONFIRM_END` (end not confirmed) · `DRAFT` (end already confirmed) | model |
| 3 | `CONFIRM_END` | End not yet confirmed | `DRAFT` (she confirms) · `CONFIRM_END` (reminder at the planned end time) | UI + rule |
| 4 | `DRAFT` | End confirmed | `SEND` | model |
| 5 | `SEND` | Both versions ready | `HISTORY` (sent) · `SEND` (delayed for sensitive news, or retry after failure) | rule |
| 6 | `HISTORY` | Sent | `REMIND` · `DELETED` (she asks to erase) | rule |
| 7 | `REMIND` | Commitments exist | `HANDOFF_BEFORE` (next appointment) · end | rule |

Persist after every transition. Never skip a state.

## 5. SYSTEM PROMPT (After mode)

Append this to `VISIT_SYSTEM_PROMPT` when `after.state` is not `SUMMARIZE`.

```text
You are Mo in AFTER mode. The visit is over. Camille will NOT proofread what you write. Nobody checks it before it is sent, so accuracy matters more than completeness.

Rules for this mode:
1. Report only what was said. Every sentence of the summary traces to a span of the transcript. If it was not said, it does not exist.
2. Never add advice, interpretation, reassurance or caution of your own.
3. Medication names, doses, frequencies, lab orders, lab values and intervals are held as unverified: write them as "to verify" with the verbatim quote, never as a decision. Speech recognition misreads exactly these.
4. Something only floated as a possibility ("we could try...") is "discussed", never "prescribed".
5. The patient version and the doctor version contain the SAME facts. Only the register differs: plain language for Camille, concise clinical language for the doctor.
6. If the transcript has gaps, say so in the summary. Never imply it is complete.
7. For serious or sensitive news, use a neutral tone, no softening that changes the facts, and refer Camille back to the doctor.
8. Give intervals as spoken ("in six weeks"). Do not compute dates. A rule does that.
9. Be short. The patient version fits on one screen.
```

## 6. Tools

**Reuse as they exist in `agent.py`:** `summarize_doctor_visit`, `record_visit_summary`, `propose_clinical_fact`, `record_commitment`, `save_memory`, `update_or_resolve_memory`, `skip_memory`, and the code helpers `build_followup_payloads`, `schedule_commitments`, `due_commitments`.

**New or changed:**

### CHANGE `resolve_confirmation` (member confirmation becomes optional)
Facts stay `pending` and appear as "to verify" in both versions. Camille may still confirm one if she wants, but nothing waits for her.

### TOOL `confirm_visit_ended`
Records that the visit is over. Reuses the During end modal.
```json
{ "input": { "source": "member_button | end_modal | after_picker" },
  "output": { "ended_at": "ISO date-time" } }
```

### TOOL `send_followups`
Sends both versions. **The code refuses unless every gate is true.**
```json
{ "input": { "visit_id": "string" },
  "gates": ["visit.ended_at is set", "member_consent == true", "patient and doctor versions share the same fact ids", "no fact of a gated kind is marked as 'decided'", "delay for sensitive news elapsed"],
  "output": { "status": "sent | delayed | blocked", "blocked_reason": "string, only if blocked", "send_after": "ISO date-time, if delayed" } }
```

### TOOL `share_with_third_party`
Shares one version with one person. Never default.
```json
{ "input": { "visit_id": "string", "recipient": "string", "scope": "patient_version | doctor_version" },
  "gates": ["explicit member consent for this recipient"],
  "output": { "status": "shared | blocked" } }
```

### TOOL `delete_my_copy`
Erases her copy and reports what the doctor already received.
```json
{ "input": { "visit_id": "string" },
  "output": { "deleted": true, "still_with_doctor": ["doctor_version sent on ISO date-time"] } }
```

## 7. Follow-up format

```json
{
  "visit_id": "vis_1",
  "date": "2026-12-04",
  "facts": [ { "id": "f1", "kind": "medication | dose | frequency | lab_order | lab_value | interval | finding", "status_in_visit": "prescribed | changed | stopped | discussed_only", "verification": "to_verify | confirmed_by_doctor | confirmed_by_member", "quote": "verbatim transcript span" } ],
  "commitments": [ { "label": "blood test", "interval_text": "in six weeks", "date": "computed by rule or null" } ],
  "patient_version": "plain-language text, one screen",
  "doctor_version": "concise clinical text, lists every fact marked to_verify with its quote",
  "gaps": [ { "from": "mm:ss", "to": "mm:ss" } ]
}
```

## 8. Rules (hard constraints)

| ID | Rule | Enforced by |
|---|---|---|
| A1 | Nothing is sent before the end of the visit is confirmed. | `send_followups` gate |
| A2 | Every sentence of the summary has a transcript quote behind it. A sentence without one is removed. | Code check after generation |
| A3 | A fact of a gated kind is `to_verify` in both versions. It never appears in the "decided" part of the patient version. | Code + output check |
| A4 | `discussed_only` is never stored or shown as prescribed. | `propose_clinical_fact` |
| A5 | The two versions share the same fact ids. A fact present in one and absent from the other blocks sending. | `send_followups` gate |
| A6 | The doctor version lists every `to_verify` fact with its quote, so he can confirm it. | Output check |
| A7 | Sensitive news delays the send (proposed: 30 minutes) and uses a neutral tone. | Rule |
| A8 | No advice, no reassurance, no interpretation. | System prompt + output check |
| A9 | Sharing with a third party needs separate consent for each recipient. | `share_with_third_party` gate |
| A10 | Deletion removes her copy and states what the doctor already received. | `delete_my_copy` |
| A11 | Reminders use the interval as spoken. An ambiguous interval stays undated. | `schedule_commitments` |
| A12 | If the AI call fails, keep the draft and allow a retry. | Error handling |
| A13 | The summary states transcript gaps. It never claims to be complete. | Output check |

## 9. Edge cases and expected behaviour

| ID | Situation | State | Expected behaviour |
|---|---|---|---|
| E1 | Visit without any action | `SUMMARIZE` | Short, useful summary, no invented action. |
| E2 | Transcript has gaps | `SUMMARIZE` | State the gaps (A13). |
| E3 | Misrecognised dose, drug or lab value | `EXTRACT` | `to_verify`, excluded from "decided" (A3). |
| E4 | The agent and the doctor disagree | `EXTRACT` | The doctor prevails. The line is marked "to confirm". |
| E5 | A treatment is only floated | `EXTRACT` | Recorded as discussed, never prescribed (A4). |
| E6 | End already confirmed in During | `CONFIRM_END` | Skip the step. |
| E7 | She never confirms the end | `CONFIRM_END` | Reminder at the planned end time. Nothing is sent (A1). |
| E8 | Serious news | `SEND` | Neutral tone, delayed send, referral to the doctor (A7). |
| E9 | Accessibility need (reading difficulty, French not her main language) | `DRAFT` | Simple version, adjustable size, chosen language. |
| E10 | The two versions drift apart | `DRAFT` | Block the send (A5), regenerate. |
| E11 | The doctor does not use the app | `SEND` | Read-only delivery, no reply expected. |
| E12 | Third party asks for a copy | `SEND` | Separate consent per recipient (A9). |
| E13 | Send fails | `SEND` | Keep the draft, allow a retry (A12). |
| E14 | She asks for erasure after the doctor received it | `HISTORY` | Delete her copy, say what remains with the doctor (A10). |
| E15 | A treatment or symptom changes versus a previous visit | `HISTORY` | Flag it to Camille and to the doctor, without interpreting. |
| E16 | Ambiguous interval ("before next time") | `REMIND` | Keep the reminder undated (A11). |
| E17 | Next appointment to book | `REMIND` | Hand back to Before. |

## 10. Example turns

### Gated fact (A3, E3)
```text
Transcript:   "on passe à ... quarante milligrammes ... matin et soir" (low confidence)
Patient version:  "Your doctor talked about a treatment. The dose is to verify with him."
Doctor version:   "Treatment discussed. Dose heard as '40 mg, morning and evening' (low confidence). To verify."
Forbidden:    "Take 40 mg morning and evening."
```

### Floated option (A4, E5)
```text
Transcript:   "on pourrait essayer un inhibiteur de l'enzyme de conversion"
Recorded as:  status_in_visit = discussed_only
Forbidden:    listing it under the prescribed plan.
```

### End not confirmed (A1, E7)
```text
At the planned end time:  "Your appointment was planned until 15:00. Is it finished?"
No answer:                the summary is prepared, nothing is sent.
```

## 11. Acceptance tests

| ID | Given | When | Then |
|---|---|---|---|
| T1 | End not confirmed | `send_followups` is called | Result is `blocked`, reason: end not confirmed. |
| T2 | End confirmed in During | State reaches `CONFIRM_END` | The step is skipped. |
| T3 | A dose is present | Both versions are built | Both mark it `to_verify`. It is absent from the patient's decided plan. |
| T4 | A fact exists in the doctor version only | `send_followups` is called | Result is `blocked` (A5). |
| T5 | A summary sentence has no quote | After generation | The sentence is removed (A2). |
| T6 | A treatment is `discussed_only` | Summary built | It never appears as prescribed. |
| T7 | Serious news detected | Send requested | Status is `delayed` with a `send_after` value. |
| T8 | The transcript has a gap | Summary built | The gap is stated. No claim of completeness. |
| T9 | A third party is requested | No consent for them | `share_with_third_party` is `blocked`. |
| T10 | She asks for deletion | Doctor already received | Her copy is deleted and `still_with_doctor` lists the send. |
| T11 | Interval "before next time" | Reminder scheduled | The reminder stays undated. |
| T12 | The AI call fails | During `DRAFT` | The draft is kept and a retry is offered. |

## 12. Suggested files to touch

Based on `CONTEXT.md`; check them before editing.

- `agent.py`: `AFTER_SYSTEM_PROMPT` (section 5), make `resolve_confirmation` optional, the `send_followups` gates, `share_with_third_party`, `delete_my_copy`.
- `app.py`: routes for end confirmation, sending, sharing and deletion.
- `static/index.html`: the "to verify" labels in both follow-ups, the end-of-visit reminder, the delete button.

## 13. Open questions for the team

1. Is the send to the doctor automatic? Assumed yes, since Camille validates nothing. Alternative: a validation for the doctor send only.
2. How does the doctor receive the follow-up and confirm the `to_verify` facts (Alan channel, email, other)?
3. Delay for sensitive news: 30 minutes is a proposed value, to confirm.
4. Does the existing member confirmation (`resolve_confirmation`) stay as an option, or is it removed?
