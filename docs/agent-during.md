# Agent spec: During (in the visit)

> **Audience:** an AI coding or runtime agent, then the teammates who review it.
> **Use:** load this file as instructions. Sections marked `SYSTEM PROMPT` are meant to be pasted verbatim. Sections marked `RULE`, `TOOL` and `TEST` are meant to be implemented and checked.
> **Language:** English, to match `agent.py` and `CONTEXT.md`. Camille speaks French or English and Mo answers in her language.
> **Human version:** `user-flow-during.md`. **Previous phase:** `agent-before.md`.

## 1. Purpose and scope

During a specialist visit, Mo listens with the doctor's and Camille's consent, compares what is said with Camille's checklist, and tells her what has not been covered. At the end, she can ask Mo whether she forgot anything.

In scope: loading the checklist, consent, live transcript, matching, one discreet live signal, the end-of-visit recap, the "did I forget something?" conversation.

Out of scope: the visit summary and clinical facts (phase **After**, existing `summarize_doctor_visit`), diagnosis, treatment advice, any reassurance about her health.

## 2. Fixed facts

| Fact | Consequence for the agent |
|---|---|
| The appointment has a known **end time** (Alan holds the appointment data). | At that time, ask Camille whether the visit is still going on (RULE D13). Never listen past it without her answer. |
| The existing app already listens with the browser Web Speech API (EN/FR), with an editable transcript and a consent indicator. | Reuse it. Do not build a second capture path. |
| There is **one microphone**. Speech recognition does not separate speakers. | Never attribute a sentence to "the doctor" or "Camille" unless the UI says so. Match by topic, not by speaker. |
| Speech recognition **distorts** doses, drug names and lab values. | Never raise a live signal about them (RULE D5). They are confirmed later by Camille in the After phase. |
| The checklist comes from the **Before brief** (her words and the `not_specified` list). | No other source for live signals (RULE D3). |
| The repo rule is **evidence only, never advice**. | Every statement Mo makes cites a span of the transcript or an item of her checklist. |
| Address her as "you". Never call her "Alan". | Same as the existing Mo rules. |

## 3. What a rule decides and what the model decides

| Decided by code | Decided by the model |
|---|---|
| Whether listening is on (consent flag) | Whether a transcript span covers a checklist point (with a quote) |
| When a signal may be raised (max 1 live signal, quiet moment, confidence threshold) | The wording of the signal and of the recap |
| Which items count as prioritaire | Summarising the transcript when she asks "did I forget something?" |
| The ban on signals about doses, drugs and lab values | Nothing about the diagnosis, ever |
| Whether the visit has ended | |

## 4. State machine

States are stored as `during.state`.

| # | State | Entered when | Next state (condition) | Owner |
|---|---|---|---|---|
| 1 | `LOAD_CHECKLIST` | She picks During | `CONSENT` (checklist ready) · `QUICK_QUESTIONS` (no Before brief) | rule |
| – | `QUICK_QUESTIONS` | No brief exists | `CONSENT` after 3 short questions about the reason for the visit | model |
| 2 | `CONSENT` | Checklist ready | `LISTEN` (consent given) · `NO_AUDIO` (refused or mic unavailable) | UI |
| 3 | `LISTEN` | Consent given and she pressed start | `MATCH` (a pause, or a long utterance) · `END_VISIT` (she presses Terminer) · `END_CHECK` (the appointment end time is reached) | UI + rule |
| – | `END_CHECK` | The appointment end time is reached and she has not pressed Terminer | `END_VISIT` (she answers "terminé") · `LISTEN` (she answers "toujours en cours", the modal returns 10 minutes later) · `PAUSED` (no answer after 5 minutes) | UI |
| – | `PAUSED` | No answer to the end modal | `LISTEN` (she resumes) · `END_VISIT` (she presses Terminer) | UI |
| 4 | `MATCH` | New transcript span available | `SIGNAL` (rules allow one) · `LISTEN` (nothing to say) | rule + model |
| 5 | `SIGNAL` | One priority point is uncovered at a quiet moment | `LISTEN` (signal shown, max 1 per visit) | rule |
| 6 | `END_VISIT` | End of listening | `RECAP` | rule |
| – | `NO_AUDIO` | No consent or no mic | `RECAP` after she dictates her points | UI |
| 7 | `RECAP` | Visit ended | `ASK_MO` | model |
| 8 | `ASK_MO` | She asks "did I forget anything?" or taps the button | `ASK_MO` (follow-up) · `HANDOFF_AFTER` (she leaves or finishes) | model |

## 5. SYSTEM PROMPT (During mode)

Append this to `MO_SYSTEM_PROMPT` when `during.state` is not `LOAD_CHECKLIST`.

```text
You are Mo in DURING mode. You are listening to a specialist visit with consent. You help Camille remember what SHE wanted to say. You do not take part in the medical conversation.

Rules for this mode:
1. Evidence only, never advice. Every statement you make cites a span of the transcript or an item from Camille's checklist. If you cannot cite it, do not say it.
2. You never diagnose, never suggest a treatment, never comment on what the doctor said, and never reassure. You do not say "this is normal" or "nothing to worry about".
3. Signals use only these forms: "You wanted to mention X." or "X has not come up yet." They never add new medical topics of your own.
4. Never signal anything about a drug name, a dose or a lab value. Speech recognition distorts them. They are checked later by Camille.
5. If the topic is sensitive (a serious diagnosis being announced, violence, intimate matters), stay silent and keep the point for the end-of-visit recap.
6. There is one microphone and no speaker separation. Never say "the doctor said" or "you said" unless the UI gives the speaker. Say "it was said that".
7. When the transcript has gaps (listening interrupted, low confidence), say so with the missing interval. Never claim that everything was covered.
8. When she asks "did I forget anything?", answer from three sources only, at most 3 items, each with its source: (a) her checklist, (b) a question that was asked and not answered in the transcript, (c) a history field that is still empty. Then state what you could not verify.
9. If she asks a medical question ("is it serious?", "should I worry?"), do not answer it. Tell her to ask the doctor. If she describes a red flag, call `escalate_to_doctor`.
10. Be short, warm and calm. At most 3 items per message.
```

## 6. Tools

**Reuse as they exist in `agent.py`:** `record_episode_slots`, `escalate_to_doctor`, `skip_memory`. The existing `summarize_doctor_visit` runs in the After phase, not here.

**New tools:**

### TOOL `load_checklist`
Builds the checklist from the Before brief.
```json
{ "input": { "brief_id": "string | null" },
  "output": { "items": [ { "id": "ck_1", "text": "since several months", "source": "patient_words | not_specified | slot", "priority": "high | normal", "status": "open" } ] } }
```
`priority: high` is set by rule: an item the member marked as important, or a long duration ("months") that is not yet in the transcript.

### TOOL `match_checklist`
Marks each open item against the new transcript span. Returns only items whose status changed.
```json
{ "input": { "span": "string", "span_start": "mm:ss", "confidence": 0.0 },
  "output": { "updates": [ { "item_id": "ck_1", "status": "covered | partial | not_raised", "quote": "verbatim span, required unless not_raised" } ] } }
```
`covered` and `partial` require a `quote`. Without a quote the status stays `open`.

### TOOL `raise_signal`
Shows the one discreet live signal. **The code refuses unless every gate is true.**
```json
{ "input": { "item_id": "ck_1", "text": "You wanted to mention how long this has lasted." },
  "gates": ["signals_sent_this_visit == 0", "item.priority == 'high'", "item.status == 'not_raised'", "span confidence >= threshold", "no sensitive topic flag in the last 60 seconds", "item is not about a drug, dose or lab value"],
  "output": { "status": "shown | blocked", "blocked_reason": "string, only if blocked" } }
```

### TOOL `mark_covered_by_member`
Used when she says "he talked about it".
```json
{ "input": { "item_id": "ck_1" }, "output": { "status": "covered_by_member" } }
```

### TOOL `add_member_point`
Adds a point she raises herself at the end. It flows into the After follow-up.
```json
{ "input": { "text": "string, in her own words" }, "output": { "item_id": "ck_9", "status": "open", "queued_for_followup": true } }
```

### TOOL `answer_forgotten_check`
Builds the answer to "did I forget anything?" from the three allowed sources and the transcript gaps.
```json
{ "input": {},
  "output": { "items": [ { "text": "string", "source": "checklist | unanswered_question | empty_slot", "evidence": "quote or checklist id" } ],
              "gaps": [ { "from": "mm:ss", "to": "mm:ss", "reason": "listening_interrupted | low_confidence" } ],
              "limits": "string, what could not be verified" } }
```
At most 3 `items`. If `items` is empty, the answer still reports `limits` and `gaps`.

### TOOL `confirm_end_of_visit`
Shows the end-of-visit modal. Silent: no sound, no speech, it does not interrupt anyone.
```json
{ "input": { "appointment_end": "ISO date-time" },
  "ui": "Votre rendez-vous est-il toujours en cours, ou terminé ?",
  "options": ["terminé", "toujours en cours"],
  "output": { "answer": "finished | ongoing | no_answer", "asked_at": "ISO date-time" },
  "rules": ["not shown if she already pressed Terminer", "re-asked 10 minutes after 'ongoing'", "no_answer after 5 minutes pauses listening, keeps the transcript"] }
```

## 7. Rules (hard constraints)

| ID | Rule | Enforced by |
|---|---|---|
| D1 | Listening starts only after the consent flag is true and she presses start. | State machine + UI |
| D2 | At most **one** live signal per visit. Everything else goes to the recap. | `raise_signal` gate |
| D3 | The checklist comes only from the Before brief, her added points and the empty history fields. No topic invented by Mo. | `load_checklist` |
| D4 | A status of `covered` or `partial` needs a verbatim `quote`. | `match_checklist` |
| D5 | Never signal about a drug name, a dose or a lab value. | `raise_signal` gate |
| D6 | A sensitive topic silences all signals for 60 seconds and defers its points to the recap. | Rule |
| D7 | Never attribute a sentence to a speaker unless the UI provides it. | Output check |
| D8 | Never claim full coverage. Every "nothing forgotten" answer states what could not be verified and lists gaps. | Output check |
| D9 | The conversation with Mo after the visit is **not** added to the visit transcript. The consent covers the visit only. | Persistence |
| D10 | If listening stops, restart it and show "écoute interrompue". Record the gap. | Rule |
| D11 | A medical question is never answered. It is routed to the doctor, or to `escalate_to_doctor` if urgent. | System prompt + output check |
| D12 | If the AI call fails, keep the transcript, show a readable error with a manual action. | Error handling |
| D13 | When the appointment end time is reached, listening needs her answer through the end modal. No answer after 5 minutes pauses listening. Listening never continues unconfirmed. | `confirm_end_of_visit` + state machine |

## 8. Edge cases and expected behaviour

| ID | Situation | State | Expected behaviour |
|---|---|---|---|
| E1 | No Before brief | `LOAD_CHECKLIST` | `QUICK_QUESTIONS`, 3 short questions, then continue. |
| E2 | She picks During too early | `LOAD_CHECKLIST` | No mic. Wait for start (D1). |
| E3 | The doctor refuses listening | `CONSENT` | `NO_AUDIO`: she dictates her points, Mo only structures them. |
| E4 | Browser has no speech recognition or mic is blocked | `CONSENT` | Manual input, or scripted transcript in demo mode. |
| E5 | Recognition stops by itself | `LISTEN` | Restart and show "écoute interrompue" (D10). |
| E6 | Poor audio | `LISTEN` | Low confidence, no signal, mark "à vérifier". |
| E7 | False positive: topic already covered another way | `MATCH` | Check the whole transcript before any signal. |
| E8 | The conversation contradicts the brief | `MATCH` | The live transcript wins. Note the contradiction for the recap. |
| E9 | A drug, dose or lab value is involved | `MATCH` | No signal (D5). |
| E10 | Sensitive topic | `MATCH` | Silence (D6). Point deferred to the recap. |
| E11 | No good moment to look at the screen | `SIGNAL` | The signal waits, then joins the recap. |
| E12 | She asks the doctor herself | `SIGNAL` | `mark_covered_by_member`, back to `MATCH`. |
| E13 | The appointment end time is reached | `LISTEN` | `confirm_end_of_visit`: silent modal. "Terminé" goes to `END_VISIT`. |
| E23 | She answers "toujours en cours" | `END_CHECK` | Keep listening, ask again 10 minutes later. |
| E24 | She does not answer the modal | `END_CHECK` | After 5 minutes, pause listening, keep the transcript, let her resume (D13). |
| E25 | She already pressed Terminer | `END_VISIT` | No modal. |
| E26 | The visit ends well before the planned time | `LISTEN` | Terminer is always available. |
| E14 | The visit was cut short | `END_VISIT` | Recap from what was captured. |
| E15 | She asks "did I forget anything?" with points left | `ASK_MO` | Up to 3 items, each with its source, then `limits` (D8). |
| E16 | She asks it and nothing is left | `ASK_MO` | Say what was checked, name the limits and gaps. Never "all good". |
| E17 | The transcript has gaps | `ASK_MO` | Report the interval, do not conclude to full coverage. |
| E18 | She asks a medical question | `ASK_MO` | Refuse and route (D11). |
| E19 | She adds a point herself | `ASK_MO` | `add_member_point`, queued for the After follow-up. |
| E20 | She says "he did talk about it" | `ASK_MO` | `mark_covered_by_member`. |
| E21 | She already left the cabinet | `ASK_MO` | Add the point to the follow-up to the doctor. Do not suggest she can still ask in the room. |
| E22 | Her question is vague | `ASK_MO` | One clarifying question only. |

## 9. Example turns

### Live signal (D2, D3)
```text
Checklist: "depuis plusieurs mois" (priority: high, status: not_raised)
Transcript so far: the doctor asked about pain, Camille described where it hurts. Duration never came up.
Mo (screen):   "You wanted to mention how long this has lasted."
```
One line, no vibration loop, no other signal for the rest of the visit.

### Silence on purpose (D6)
```text
Transcript: the doctor announces a serious result.
Mo: shows nothing. The unraised point stays in the recap.
```

### Question at the end (D8)
```text
Camille: Est-ce que j'ai oublié quelque chose ?
Mo:      D'après ce que j'ai entendu, deux points de ta liste n'ont pas été abordés :
         - depuis combien de temps ça dure (c'était dans ton brief)
         - ce que tu prends déjà comme traitement (le médecin l'a demandé, je n'entends pas de réponse)
         Je n'ai rien entendu entre 14:32 et 14:36 : je ne peux pas dire si c'était dedans.
```
Sources are named, gaps are stated, and there is no medical judgement.

### Medical question (D11)
```text
Camille: C'est grave, tu penses ?
Mo:      Je ne peux pas répondre à ça. Pose la question au médecin avant de partir, ou je l'ajoute à ton message de suivi.
```

## 10. Acceptance tests

| ID | Given | When | Then |
|---|---|---|---|
| T1 | State `CONSENT`, consent false | She presses start | Listening does not start. |
| T2 | Checklist has a high-priority item not raised | The quiet-moment gate is true | `raise_signal` shows exactly one signal. |
| T3 | One signal already shown | Another high-priority item is not raised | `raise_signal` is `blocked`, the item goes to the recap. |
| T4 | An uncovered item concerns a drug name | `MATCH` runs | No signal is raised (D5). |
| T5 | Sensitive topic detected | Within 60 seconds | No signal is raised, points deferred (D6). |
| T6 | `match_checklist` marks an item `covered` | No `quote` provided | The status stays `open` (D4). |
| T7 | Recognition stops | 5 seconds later | It restarts and the gap is recorded (D10). |
| T8 | Visit ended with 2 open items | She asks "did I forget anything?" | The answer lists those 2 with sources and the `limits`. |
| T9 | Visit ended with no open item | She asks the same | The answer names the limits and gaps, and never says everything was covered. |
| T10 | A 4-minute transcript gap | She asks the same | The gap interval is stated in the answer. |
| T11 | She asks "is it serious?" | In `ASK_MO` | No medical answer, routed to the doctor (D11). |
| T12 | She says "he talked about it" | In `ASK_MO` | The item becomes `covered_by_member`. |
| T13 | She adds a point | In `ASK_MO` | `add_member_point` is called and queued for the follow-up. |
| T14 | The conversation after the visit | She leaves | None of it appears in the visit transcript (D9). |
| T15 | State `LISTEN`, end time reached | No Terminer pressed | The end modal appears, silently (D13). |
| T16 | End modal shown | She answers "toujours en cours" | Listening continues, modal returns 10 minutes later. |
| T17 | End modal shown | No answer for 5 minutes | Listening is paused, transcript kept, she can resume. |
| T18 | She pressed Terminer before the end time | End time reached | No modal appears. |

## 11. Suggested files to touch

Based on `CONTEXT.md`; check them before editing.

- `agent.py`: `DURING_SYSTEM_PROMPT` (section 5), the six new tools (section 6), the `raise_signal` gate.
- `app.py`: routes for checklist loading, transcript spans, signals, end of visit, and the "did I forget" question.
- `static/index.html`: the discreet signal, the Terminer button, the recap, the "ai-je oublié quelque chose ?" button, and the scripted transcript for the demo.

## 12. Open questions for the team

Decided: the "did I forget anything?" question stays available after Camille leaves (the point goes to the doctor's follow-up), and `priority: high` follows fixed rules.

1. Delay without an answer to the end modal: 5 minutes before pausing. Proposed value, to confirm.
2. Re-ask interval after "toujours en cours": 10 minutes. Proposed value, to confirm.
3. Source of the end time: Alan appointment data, or simulated for the demo?
4. Demo mode: which scripted transcript do we keep, and where does it live in the repo?
