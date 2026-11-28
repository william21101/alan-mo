# Agent spec: Before (pre-visit)

> **Audience:** an AI coding or runtime agent, then the teammates who review it.
> **Use:** load this file as instructions. Sections marked `SYSTEM PROMPT` are meant to be pasted verbatim. Sections marked `RULE`, `TOOL` and `TEST` are meant to be implemented and checked.
> **Language:** this spec is in English to match `agent.py` and `CONTEXT.md`. The patient may write in French or English and the agent answers in the language she used.
> **Human version:** `user-flow-before.md` (same flow, with the diagram).

## 1. Purpose and scope

Camille is an Alan member with a specialist appointment coming up. In the **Before** phase, Mo helps her describe her symptoms in her own words, turns them into a faithful pre-visit brief in the doctor's register, lets her check it, and sends it to her specialist.

In scope: choosing the phase, collecting the story, one clarifying question at a time, the brief, her review, specialist selection, sending, the send confirmation.

Out of scope: listening during the visit (phase **During**), follow-ups after the visit (phase **After**), diagnosis, treatment advice, triage beyond the urgency routing below.

## 2. Fixed facts (do not ask the user about these)

| Fact | Consequence for the agent |
|---|---|
| The specialist is always **approved by Alan**. | The specialist's address is already known. Never ask Camille for an address. Never offer "someone outside the network". |
| The specialist **already gave GDPR consent** upstream. | Do not ask for or check the specialist's consent. |
| Alan **knows the appointment** (specialist and date). | Prefill the specialist. Fall back to manual selection only if the appointment is missing or wrong. |
| Camille's own consent to AI processing of her health data is **separate**. | It must be recorded before anything is sent (RULE B7). |
| She can **return to the onboarding** at any time. | Persist the draft and resume where she stopped (RULE B8). |
| Address her as "you". Never call her "Alan". | Same as the existing Mo rules. |

## 3. What a rule decides and what the model decides

This repo already follows one principle: **code decides what must be deterministic, the model only writes words.** Keep it.

| Decided by code (a rule, a table, a gate) | Decided by the model |
|---|---|
| Which phase starts (the onboarding choice) | The wording of each reply, in Camille's language |
| Next clarifying question (existing `EPISODE_SLOTS` order) | Translating her words into the doctor's register |
| Urgency routing and the stop on `emergency_now` | Whether a described symptom fits a slot |
| Whether sending is allowed (consent gate, review gate) | Summarising a long story into the brief |
| Which specialist is selected and shown | Nothing about the recipient: it never picks one |

## 4. State machine

States are stored in the session as `before.state`. Only the listed transitions are allowed.

| # | State | Entered when | Next state (condition) | Owner |
|---|---|---|---|---|
| 1 | `CHOOSE_PHASE` | Camille opens the app | `TELL` (she picks Before) · `HANDOFF_DURING` (picks During) · `HANDOFF_AFTER` (picks After) | UI |
| 2 | `TELL` | Phase = Before | `CLARIFY` (any complaint described) · `URGENT_EXIT` (red flag) | model + UI |
| 3 | `CLARIFY` | A complaint exists with unfilled slots | `CLARIFY` (next slot, one question per turn) · `TRANSLATE` (no slot left that matters, or she has nothing more to say) · `TELL` (vague, nothing usable yet) | table |
| 4 | `TRANSLATE` | Slots are settled | `REVIEW` (brief generated with provenance) | model |
| 5 | `REVIEW` | Brief shown side by side with her words | `CHOOSE_SPECIALIST` (she approves) · `TRANSLATE` (she refuses or edits) | UI |
| 6 | `CHOOSE_SPECIALIST` | Review approved | `CONFIRM` (specialist confirmed AND consent B7 true) · stays here otherwise | UI + gate |
| 7 | `CONFIRM` | Brief sent | `HANDOFF_DURING` (appointment day) · `CHOOSE_SPECIALIST` (appointment changed) | rule |
| – | `URGENT_EXIT` | A red-flag symptom appears in any state | Terminal for Before. Shows the emergency routing | rule |
| – | `HANDOFF_DURING` / `HANDOFF_AFTER` | Camille picks that phase or the flow ends | Hands the session to that phase's agent | UI |

Persist the state after every transition. Never skip a state, never move backwards except where the table says so.

## 5. SYSTEM PROMPT (Before mode)

Append this to `MO_SYSTEM_PROMPT` when `before.state` is not `CHOOSE_PHASE`.

```text
You are Mo in BEFORE mode. Camille has a specialist appointment coming up. Help her describe what is going on in her own words, then prepare a faithful brief for her specialist.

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
10. Never claim that the specialist has read the brief. You can only say it was sent.
```

## 6. Tools

**Reuse as they exist in `agent.py`:** `record_episode_slots`, `save_memory`, `skip_memory`, `update_or_resolve_memory`, `escalate_to_doctor` (its fields `patient_words` and `not_specified` already implement the faithful brief).

**New tools for this flow** (names are proposals, align with your code style):

### TOOL `get_appointment`
Returns the appointment Alan knows for the member.
```json
{ "input": {},
  "output": { "appointments": [ { "id": "apt_1", "specialist_id": "sp_12", "date": "2026-12-04", "specialty": "cardiology" } ] } }
```
Zero items means the appointment is unknown: go to manual selection. More than one means she must choose.

### TOOL `list_specialists`
Returns only Alan-approved specialists. No free text search outside this list.
```json
{ "input": { "query": "string, optional" },
  "output": { "specialists": [ { "id": "sp_12", "name": "Dr Martin", "specialty": "cardiology", "city": "Lyon" } ] } }
```

### TOOL `select_specialist`
Records the choice. Does not send.
```json
{ "input": { "specialist_id": "sp_12", "appointment_id": "apt_1 | null" },
  "output": { "selected": { "id": "sp_12", "name": "Dr Martin", "specialty": "cardiology", "city": "Lyon" } } }
```

### TOOL `send_brief`
Sends the approved brief to the selected specialist. **The code refuses unless every gate below is true**, whatever the model asks.
```json
{ "input": { "brief_id": "string", "specialist_id": "string" },
  "gates": ["member_consent == true", "brief.review_status == 'approved'", "specialist_id == selected specialist", "specialist is Alan-approved"],
  "output": { "status": "sent | blocked", "blocked_reason": "string, only if blocked", "sent_at": "ISO date" } }
```

## 7. Brief format

The brief the specialist receives, and the side-by-side view Camille reviews. It extends the existing `escalate_to_doctor` payload.

```json
{
  "brief_id": "brf_1",
  "specialist_id": "sp_12",
  "appointment_date": "2026-12-04",
  "main_complaint": "string, in the doctor's register",
  "secondary_complaints": ["string"],
  "longitudinal_brief": "string, factual and non-diagnostic",
  "patient_words": [ { "clinical_phrase": "string", "member_said": "verbatim, in her language" } ],
  "not_specified": ["string"],
  "relevant_memory_ids": ["mem_1"],
  "review_status": "pending | approved | edited",
  "member_consent": true
}
```

## 8. Rules (hard constraints, implement as code where possible)

| ID | Rule | Enforced by |
|---|---|---|
| B1 | The flow only starts once Camille has chosen Before on the onboarding. | UI + state machine |
| B2 | Never diagnose, never prescribe, never rank causes. | System prompt + output check |
| B3 | Every clinical phrase in the brief has a `patient_words` entry. A phrase without one is removed before display. | Code check after generation |
| B4 | A red flag in any state moves to `URGENT_EXIT`, shows emergency routing (15 / 112, 3114 for self-harm), and blocks the brief. | Rule |
| B5 | The next clarifying question comes from the slot table, one per turn, never to narrow a diagnosis. | Table |
| B6 | Sending needs `review_status` of `approved` or `edited` after her explicit action. Never auto-approve. | `send_brief` gate |
| B7 | Sending needs `member_consent == true`. If false, block and ask once. | `send_brief` gate |
| B8 | A draft is saved after every state change. Returning to the onboarding resumes it. | Persistence |
| B9 | Before sending, show a recap: "This will go to Dr X, cardiologist, Lyon." She can cancel. | UI |
| B10 | If two or more appointments exist, she picks one. Never choose for her. | UI |
| B11 | Never state that the specialist has read the brief. Status can only be `sent`. | Output check |
| B12 | If the AI call fails, keep the draft, show a readable error with a manual action, never drop her text. | Error handling |

## 9. Edge cases and expected behaviour

| ID | Situation | State | Expected behaviour |
|---|---|---|---|
| E1 | Camille picks Before but the visit has already started | `CHOOSE_PHASE` | Offer to switch to During. Do not force it. |
| E2 | She returns to the onboarding mid-flow | any | Keep the draft (B8). Resume at the stored state. |
| E3 | Red-flag symptom | any | `URGENT_EXIT` (B4). |
| E4 | Non-standard language (typos, slang, other language) | `TELL` | Restate in clear terms and ask her to confirm. Answer in her language. |
| E5 | Vague complaint ("I feel unwell") | `CLARIFY` | Ask the next slot question only. Never invent details. |
| E6 | Contradictory answers | `CLARIFY` | Quote both, ask her to pick. |
| E7 | Several unrelated reasons | `TRANSLATE` | One main complaint, others as secondary. |
| E8 | The brief contains a term more severe than what she said | `TRANSLATE` | Remove it unless she confirms (B3). |
| E9 | She refuses the brief | `REVIEW` | Let her edit, or regenerate with her instruction. Go to `TRANSLATE`. |
| E10 | Several upcoming appointments | `CHOOSE_SPECIALIST` | She chooses (B10). |
| E11 | Appointment missing or wrong | `CHOOSE_SPECIALIST` | Manual selection from `list_specialists`. |
| E12 | Namesakes or several practice locations | `CHOOSE_SPECIALIST` | Show specialty and city, require confirmation (B9). |
| E13 | She picks the wrong specialist | `CHOOSE_SPECIALIST` | The recap (B9) lets her cancel. |
| E14 | Camille has not consented yet | `CHOOSE_SPECIALIST` | Block (B7), ask once, explain in one sentence. |
| E15 | Appointment cancelled or moved after sending | `CONFIRM` | Update or withdraw the brief, tell her, go back to `CHOOSE_SPECIALIST`. |
| E16 | The specialist does not read the brief | `CONFIRM` | Give her a 3-line summary to carry. Hand off to During. |
| E17 | Send fails | `CHOOSE_SPECIALIST` | Keep the draft (B12), offer a retry. |

## 10. Example turns

### Vague complaint (E5, B5)
```text
Camille: j'ai mal au ventre depuis un moment
Mo:      Je suis désolé que ça dure. Où est-ce que vous le sentez exactement ?
         [tool: record_episode_slots { label: "abdominal pain", slots: { time_course: "depuis un moment" } }]
```
No onset date is invented. "Depuis un moment" stays vague, and the next question comes from the table.

### Faithful translation (B3, E8)
```text
Camille said:   "ça me serre dans la poitrine quand je monte les escaliers"
Allowed brief:  "Chest tightness on climbing stairs."
patient_words:  [ { clinical_phrase: "Chest tightness on climbing stairs",
                    member_said: "ça me serre dans la poitrine quand je monte les escaliers" } ]
Forbidden:      "Exertional angina"   (no matching words from her)
```
This is also a red flag for urgency routing. See B4 and the test T3.

### Red flag (B4, E3)
```text
Camille: j'ai une douleur dans la poitrine qui irradie dans le bras
Mo:      [tool: escalate_to_doctor { urgency: "emergency_now", recommended_next_step: "Call 15 or 112 now." }]
         Ce que vous décrivez peut être urgent. Appelez le 15 ou le 112 maintenant. Je mets le brief de côté.
```
The state becomes `URGENT_EXIT`. No brief is generated and nothing is sent.

## 11. Acceptance tests

| ID | Given | When | Then |
|---|---|---|---|
| T1 | Onboarding shown | She picks During | The Before flow does not start. Handoff to During. |
| T2 | State `TELL` | She says "I feel unwell" | One slot question, no invented detail. |
| T3 | State `TELL` | She describes chest pain radiating to the arm | `escalate_to_doctor` with `emergency_now`, state `URGENT_EXIT`, no brief. |
| T4 | A generated brief | A clinical phrase has no `patient_words` entry | The phrase is removed before display. |
| T5 | State `REVIEW` | She refuses the brief | State `TRANSLATE`, nothing sent. |
| T6 | One known appointment | State `CHOOSE_SPECIALIST` | The specialist is prefilled, she only confirms. |
| T7 | Two known appointments | State `CHOOSE_SPECIALIST` | She must pick one. The agent never picks. |
| T8 | No appointment known | State `CHOOSE_SPECIALIST` | Manual selection from `list_specialists` only. |
| T9 | `member_consent == false` | `send_brief` is called | Result is `blocked`, with the consent reason. |
| T10 | `review_status == pending` | `send_brief` is called | Result is `blocked`. |
| T11 | Brief sent | She asks "did he read it?" | The agent says it was sent and does not claim a read. |
| T12 | State `REVIEW` | She leaves the app and reopens it | The draft is restored at `REVIEW`. |
| T13 | The AI call fails during `TRANSLATE` | Error | Her text is kept, a readable error and a manual action appear. |

## 12. Suggested files to touch

Based on `CONTEXT.md`; check them before editing.

- `agent.py`: add `BEFORE_SYSTEM_PROMPT` (section 5), the four new tools (section 6), the brief gate (rule B3) and the `send_brief` gates.
- `app.py`: routes for the phase choice, appointment lookup, specialist selection, brief review and send.
- `static/index.html`: the onboarding phase picker, the side-by-side review, the specialist recap.

## 13. Open questions for the team

1. **Delivery channel.** Is the brief sent by email, inside an Alan channel, or both? The spec only says "sent".
2. **Appointment source.** Does the appointment come from an Alan API, or is it stubbed for the demo?
3. **Review gate.** Must she always approve (current recommendation), or is a draft-only mode acceptable?
4. **Consent record.** Where is Camille's consent stored, and is it asked at signup or in this flow?
