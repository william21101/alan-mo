# Project Context — Mo (AI Health Hack #2: Alan × Qovery × AWS)

> Share or reference this file (`CONTEXT.md`) in any new conversation so agents stay in sync.
> **Security:** Never put API keys or secrets in this file — they live in `.env` (gitignored).

## 1. Hackathon & Challenge Target
- **Event:** AI Health Hack #2 (Alan × Qovery × AWS), Sat 28 Nov 2026, Alan HQ Paris.
- **Deadline:** **18:00** — submit on Devpost (`ai-health-hack-2.devpost.com`) + Qovery challenge links on `https://hackathon2026.qovery.com/team`.
- **Target tracks:**
  - **Main Track (€2,000 / €1,000 / €500):** Build a product that helps people stay healthy.
  - **Alan — Mo (€200):** *"Build a health companion that remembers you, acts for you, and speaks first at the right moment."*
    - Jury criteria: (1) Live demo on a realistic person over time, not slides; (2) **Depth on 1 dimension** beats shallow coverage of all 3; (3) **Judgment** — what it chose *not* to say/do + clean doctor escalation (never diagnose); (4) **Product taste** — would a real person keep it on their phone?
  - **Qovery side challenges (3 × €200 raffle):**
    - 01 Live on Qovery (verified on initial v0 deploy)
    - 02 Claude in production via gateway (verified on initial v0 deploy)
    - 03 Ship like a team — PR Preview Environment (not done yet; quick to enable when ready to push)
- **Thryve dataset:** Downloaded locally to `data/` (gitignored, hackathon-only license), **intentionally NOT used** in our Mo prototype.

## 2. Product Concept & Direction
- **Pull-based health companion** (NOT an always-on background surveillance agent) going deep on **Longitudinal Memory + Judgment** and **Doctor's Visit Listening**:
  1. **Multi-session longitudinal memory:** Users open Mo in dated sessions over weeks/months (`Jan 12`, `Feb 04`, …). Each new session intentionally receives **no prior raw chat transcript** — cross-session recall comes strictly from curated longitudinal memory.
  2. **Memory judgment & lifecycle:** `save_memory` (durable clinical facts, meds, labs, preferences, temporary acute episodes), `update_or_resolve_memory` (evolves facts or fades out resolved acute illnesses), `skip_memory` (explicitly logs casual/non-clinical noise Mo declined to store), and `escalate_to_doctor` (non-diagnostic longitudinal pre-visit brief citing linked memory IDs).
  3. **Doctor's Visit Listening & Medical History Timeline:** During a doctor's appointment (with consent indicator), Mo listens via browser Web Speech API (`EN`/`FR`, with editable transcript + 1-click sample fallback), summarizes the visit strictly grounded in the transcript (`record_visit_summary`), saves the full conversation & summary under the **appointment date** in the chronological Medical History Timeline, and syncs durable updates into Memory Vault (skipping small talk). Past visits are injected into future sessions.

## 3. Codebase & Architecture
- `agent.py` — Claude tool-use loop (`anthropic` SDK pointed at hackathon Bedrock gateway), `MO_SYSTEM_PROMPT`, `VISIT_SYSTEM_PROMPT`, tools (`save_memory`, `update_or_resolve_memory`, `skip_memory`, `escalate_to_doctor`, `record_visit_summary`), `run_mo_chat()`, `summarize_doctor_visit()`, JSON persistence in `state.json` (gitignored).
- `app.py` — FastAPI backend:
  - `GET /`, `GET /health`, `GET /api/state`
  - `POST /api/chat` (`{message, model}`)
  - `POST /api/sessions` (`{date_label}`), `POST /api/sessions/{id}/select`
  - `DELETE /api/memories/{id}`, `POST /api/memories/{id}/status`
  - `POST /api/visits/summarize` (`{transcript, appointment_date, doctor_name, specialty, model}`), `DELETE /api/visits/{id}`
  - `POST /api/reset`
- `static/index.html` — Single-file Tailwind + vanilla JS minimalist **iPhone 16 Pro iOS shell** (proportionally scaled `393×852` frame on desktop, native full-bleed PWA on real phones), reactive Dynamic Island, 3 native bottom tabs (`Mo`, `Timeline`, `Memory`), in-phone Visit Listening & Session sheets, and discreet desktop trace/model/reset bar.
- `during.py` — **During phase** (docs/agent-during.md), deterministic, no model call: checklist from the Before brief (D3), span matching with mandatory verbatim quote (D4), `raise_signal` gate (max 1 signal, no drug/dose/lab, 60 s sensitive silence), end-of-visit check (D13: modal at end time, re-ask 10 min, pause after 5 min), "did I forget anything?" answer (max 3 items + gaps + limits), medical-question refusal. State persisted as `state.json → during`. Tests: `tests/test_during.py` (acceptance T1–T18).
  - Routes `/api/during/*` (start, quick-questions, consent, listen/start, span, gap, tick, end-answer, resume, finish, no-audio, covered-by-member/{id}, point, ask, handoff, reset). Hand-off reuses `POST /api/visits/summarize` (After phase).
  - UI: `▶ Pendant le RDV` on the Timeline tab opens a full-screen overlay styled from `docs/design-system-reference` (`.dz-*` classes, tokens on `:root`). Consent toggle and end-of-visit modal are marked placeholders (not in the design system). Demo mode plays a scripted transcript with a simulated end time of 60 s.
- `static/manifest.json` — iOS/Android standalone PWA manifest.
- `static/mo-avatar.png`, `static/mo-hero.png` — Optimized Alan marmot mascots from `alan.com/en/mo-terms-and-conditions`.
- `Dockerfile`, `requirements.txt`, `.env.example`, `.gitignore`, `.dockerignore`.

## 4. Local Development & Credentials
- **Start local server:**
  ```bash
  .venv/bin/uvicorn app:app --reload --host 127.0.0.1 --port 8000
  ```
- **Env vars in `.env` (gitignored):**
  - `HACKATHON_AI_BASE_URL` — `https://ze800a795-zaa24ca99-gtw.qovery.dev`
  - `HACKATHON_AI_KEY` — Team app key ($30 reserved budget; supports `claude-sonnet`, `claude-haiku`, `titan-embed`)
  - `HACKATHON_AI_CODING_KEY` — Team coding key ($120 budget for Claude Code)

## 5. Qovery & GitHub Infrastructure
- **GitHub Repo (public, `auto_deploy: true`):** `https://github.com/william21101/alan-mo`
- **Qovery CLI:** Installed (`1.189.0`) and authenticated (`github|18132195`).
- **Qovery IDs:**
  - Organization: `Qovery x Alan x AWS Hackathon` (`ce33faa5-2aec-4d8b-b828-a0db95a02e78`)
  - Cluster: `Hackathon Cluster 1` (`3bfa4a28-1a52-43f3-8e9e-be96c027ec0d`, `DEPLOYED`)
  - Project: `team-a wonderful life` (`499ae038-b589-431a-8ba0-33a525494031`)
  - Environment: `production` (`97e832c4-a8f9-47d2-a7a2-c7f1e1331652`)
  - Service: `mo-sandbox` (`ecd280af-2956-4500-918d-474a5a34183b`, port 8000, `/health`)
- **Live Public URL:** `https://z97e832c4-zc3fda1de-gtw.z3bfa4a28.rustrocks.me`
- **Current sync status:** Latest iPhone 16 Pro iOS demo (animated mascot, longitudinal memory, Doctor's Visit Listening & Medical History Timeline) deployed on Qovery `production`.

## 6. Working Rules & Design Preferences
- **Do NOT run `git` commit/push or deploy to Qovery** until the user explicitly asks.
- **UI taste:** Keep it serene, minimalist, and uncluttered — keep the animated Muse-style living Mo orb (no orbiting dots; bust portraits anchored flush to the bottom rim with `object-bottom` so the torso is never visibly cut off).
- **Privacy/Security:** Never commit `.env`, `state.json`, or `data/`. Address the patient as "you" (never call the patient "Alan").
